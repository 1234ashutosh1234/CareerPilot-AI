"""Candidate profile read and update service."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.candidate_profile import CandidateProfile
from app.repositories.profile_repository import ProfileRepository
from app.repositories.user_repository import UserRepository
from app.schemas.profile import CandidateProfileUpdateRequest
from app.services.profile_provenance import (
    LIST_FIELD_TO_KIND,
    compute_origin_key,
    records_match_for_reconciliation,
)

SKILL_CATEGORIES: tuple[str, ...] = (
    "programming_languages",
    "frameworks",
    "databases",
    "ai_ml_skills",
)
ALL_SKILL_CATEGORIES: tuple[str, ...] = (*SKILL_CATEGORIES, "skills")


def _normalize_item_for_diff(entry: dict[str, Any]) -> dict[str, Any]:
    """Build a canonical content snapshot ignoring sync_source and empty/whitespace variance."""
    normalized: dict[str, Any] = {}
    for key, val in entry.items():
        if key in {"sync_source", "origin_key"}:
            continue
        if isinstance(val, str):
            clean = val.strip()
            if clean:
                normalized[key] = clean
        elif isinstance(val, list):
            clean_list = [str(v).strip() for v in val if str(v).strip()]
            if clean_list:
                normalized[key] = clean_list
        elif val is not None:
            normalized[key] = val
    return normalized


def _dedupe_skill_list(values: list[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for val in values or []:
        clean = str(val or "").strip()
        if not clean:
            continue
        low = clean.lower()
        if low not in seen:
            seen.add(low)
            result.append(clean)
    return result


def _copy_skill_provenance(raw: object) -> dict[str, dict[str, str]]:
    copied: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return copied
    for cat in ALL_SKILL_CATEGORIES:
        cat_map = raw.get(cat)
        if isinstance(cat_map, dict):
            copied[cat] = {
                str(k).strip().lower(): str(v)
                for k, v in cat_map.items()
                if str(k).strip() and v in {"resume", "manual", "user_confirmed"}
            }
    return copied


class ProfileService:
    """Manages reading and user-verified editing of CandidateProfile."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._profiles = ProfileRepository(session)
        self._users = UserRepository(session)

    async def get_profile(self, user_id: UUID) -> CandidateProfile:
        """Fetch or initialize the authenticated user's CandidateProfile."""
        profile = await self._profiles.get_or_create_for_user(user_id)
        await self._session.commit()
        await self._session.refresh(profile)
        return profile

    async def update_profile(
        self, user_id: UUID, payload: CandidateProfileUpdateRequest
    ) -> CandidateProfile:
        """Persist user-edited profile fields without logging PII."""
        profile = await self._profiles.get_or_create_for_user(user_id)
        updates = payload.model_dump(exclude_unset=True, mode="json")

        confirmed_payload = updates.pop("confirmed_skills", None)
        incoming_prov_payload = _copy_skill_provenance(updates.pop("skill_provenance", None))

        existing_links = dict(profile.links or {})
        skill_prov = _copy_skill_provenance(existing_links.get("_skill_provenance"))
        existing_cat_lowers: dict[str, set[str]] = {
            cat: {
                str(v).strip().lower()
                for v in (getattr(profile, cat, None) or [])
                if str(v).strip()
            }
            for cat in ALL_SKILL_CATEGORIES
        }

        for list_field, section_kind in LIST_FIELD_TO_KIND.items():
            if list_field in updates and isinstance(updates[list_field], list):
                existing_items = [
                    dict(x)
                    for x in (getattr(profile, list_field, None) or [])
                    if isinstance(x, dict)
                ]
                existing_by_snapshot: list[tuple[dict[str, Any], dict[str, Any]]] = [
                    (_normalize_item_for_diff(stored), stored) for stored in existing_items
                ]
                existing_by_origin = {
                    str(stored.get("origin_key")): stored
                    for stored in existing_items
                    if stored.get("origin_key")
                }
                existing_by_evidence = {
                    str(stored.get("evidence_text")): stored
                    for stored in existing_items
                    if stored.get("evidence_text")
                }
                stamped_list = []
                for entry in updates[list_field]:
                    item = dict(entry)
                    incoming_snapshot = _normalize_item_for_diff(item)
                    matched_stored: dict[str, Any] | None = None
                    for stored_snapshot, stored_item in existing_by_snapshot:
                        if stored_snapshot == incoming_snapshot:
                            matched_stored = stored_item
                            break

                    origin_stored: dict[str, Any] | None = None
                    if item.get("origin_key"):
                        origin_stored = existing_by_origin.get(str(item.get("origin_key")))
                    if origin_stored is None and item.get("evidence_text"):
                        origin_stored = existing_by_evidence.get(str(item.get("evidence_text")))
                    if origin_stored is None and item.get("source_resume_id"):
                        candidates = [
                            stored
                            for stored in existing_items
                            if str(stored.get("source_resume_id") or "")
                            == str(item.get("source_resume_id") or "")
                            and records_match_for_reconciliation(section_kind, stored, item)
                        ]
                        if len(candidates) == 1:
                            origin_stored = candidates[0]
                        else:
                            section_candidates = [
                                stored
                                for stored in existing_items
                                if str(stored.get("source_resume_id") or "")
                                == str(item.get("source_resume_id") or "")
                                and str(stored.get("source_section") or "")
                                == str(item.get("source_section") or "")
                            ]
                            if len(section_candidates) == 1:
                                origin_stored = section_candidates[0]

                    if matched_stored is not None:
                        if not item.get("origin_key") and matched_stored.get("origin_key"):
                            item["origin_key"] = matched_stored["origin_key"]
                        # Unchanged record: preserve original sync_source.
                        item["sync_source"] = matched_stored.get("sync_source")
                    else:
                        if origin_stored is not None:
                            for meta_field in (
                                "origin_key",
                                "source_resume_id",
                                "source_resume_version",
                                "evidence_text",
                                "source_section",
                            ):
                                if not item.get(meta_field) and origin_stored.get(meta_field):
                                    item[meta_field] = origin_stored[meta_field]
                        has_resume_provenance = bool(
                            item.get("origin_key")
                            or item.get("source_resume_id")
                            or item.get("source_resume_version") is not None
                            or item.get("evidence_text")
                            or item.get("source_section")
                            or item.get("sync_source") in {"resume", "manual_override"}
                        )
                        if has_resume_provenance:
                            # Backfill origin_key from the pre-edit stored extraction record
                            # so legacy v2.1 records keep a stable identity before user edits.
                            if not item.get("origin_key") and origin_stored is not None:
                                item["origin_key"] = compute_origin_key(section_kind, origin_stored)
                            item["sync_source"] = "manual_override"
                        else:
                            item["sync_source"] = "manual"
                    stamped_list.append(item)
                updates[list_field] = stamped_list

        # Reconcile skill provenance for edited/added/deleted/confirmed skills without marking
        # unchanged resume-extracted skills as manual merely because Save was clicked.
        for cat in ALL_SKILL_CATEGORIES:
            if cat in updates and isinstance(updates[cat], list):
                cleaned_list = _dedupe_skill_list(updates[cat])
                updates[cat] = cleaned_list
                prev_map = dict(skill_prov.get(cat, {}))
                req_cat_prov = incoming_prov_payload.get(cat, {})
                next_map: dict[str, str] = {}
                for skill in cleaned_list:
                    low = skill.lower()
                    if low not in existing_cat_lowers[cat]:
                        # User added a brand-new skill to this category.
                        next_map[low] = "manual"
                    else:
                        existing_state = prev_map.get(low)
                        req_state = req_cat_prov.get(low)
                        if req_state in {"user_confirmed", "manual"} and existing_state != "manual":
                            next_map[low] = req_state
                        elif existing_state:
                            next_map[low] = existing_state
                skill_prov[cat] = next_map

        # Apply explicit UI skill_provenance promotions even if category lists weren't modified.
        for cat in ALL_SKILL_CATEGORIES:
            req_cat_prov = incoming_prov_payload.get(cat, {})
            if not req_cat_prov:
                continue
            current_vals = (
                updates[cat]
                if cat in updates and isinstance(updates[cat], list)
                else (getattr(profile, cat, None) or [])
            )
            present_lows = {str(v).strip().lower() for v in current_vals if str(v).strip()}
            cat_map = dict(skill_prov.get(cat, {}))
            for low, state in req_cat_prov.items():
                if low in present_lows and state in {"user_confirmed", "manual"}:
                    if state == "user_confirmed" and cat_map.get(low) == "manual":
                        continue
                    cat_map[low] = state
            skill_prov[cat] = cat_map

        # Apply explicit confirmed_skills payload.
        if isinstance(confirmed_payload, list):
            confirm_set = {str(v).strip().lower() for v in confirmed_payload if str(v).strip()}
            for cat in ALL_SKILL_CATEGORIES:
                current_vals = (
                    updates[cat]
                    if cat in updates and isinstance(updates[cat], list)
                    else (getattr(profile, cat, None) or [])
                )
                present_lows = {str(v).strip().lower() for v in current_vals if str(v).strip()}
                cat_map = dict(skill_prov.get(cat, {}))
                for low in confirm_set & present_lows:
                    if cat_map.get(low) != "manual":
                        cat_map[low] = "user_confirmed"
                skill_prov[cat] = cat_map
        elif isinstance(confirmed_payload, dict):
            for cat, raw_list in confirmed_payload.items():
                if cat not in ALL_SKILL_CATEGORIES or not isinstance(raw_list, list):
                    continue
                current_vals = (
                    updates[cat]
                    if cat in updates and isinstance(updates[cat], list)
                    else (getattr(profile, cat, None) or [])
                )
                present_lows = {str(v).strip().lower() for v in current_vals if str(v).strip()}
                cat_map = dict(skill_prov.get(cat, {}))
                for val in raw_list:
                    low = str(val or "").strip().lower()
                    if low in present_lows and cat_map.get(low) != "manual":
                        cat_map[low] = "user_confirmed"
                skill_prov[cat] = cat_map

        for field_name, value in updates.items():
            setattr(profile, field_name, value)

        # Keep unified skills list and its provenance synchronized when category arrays are edited.
        if (
            any(k in updates for k in SKILL_CATEGORIES)
            and "skills" not in updates
        ):
            combined_cat_skills = _dedupe_skill_list(
                [
                    *(profile.programming_languages or []),
                    *(profile.frameworks or []),
                    *(profile.databases or []),
                    *(profile.ai_ml_skills or []),
                ]
            )
            cat_prov_lookup: dict[str, str] = {}
            for cat in SKILL_CATEGORIES:
                for low, state in skill_prov.get(cat, {}).items():
                    if state in {"manual", "user_confirmed"} or low not in cat_prov_lookup:
                        cat_prov_lookup[low] = state
            flat_prev_map = dict(skill_prov.get("skills", {}))
            removed_from_cats = set()
            for cat in SKILL_CATEGORIES:
                if cat in updates:
                    new_lows = {s.lower() for s in (getattr(profile, cat, None) or [])}
                    removed_from_cats |= existing_cat_lowers[cat] - new_lows

            # Preserve flat-only skills that were not explicitly removed from a category edit.
            kept_flat_extra = [
                str(s).strip()
                for s in (profile.skills or [])
                if str(s).strip()
                and str(s).strip().lower() not in {x.lower() for x in combined_cat_skills}
                and str(s).strip().lower() not in removed_from_cats
            ]
            profile.skills = _dedupe_skill_list([*combined_cat_skills, *kept_flat_extra])
            next_flat_map: dict[str, str] = {}
            for skill in profile.skills:
                low = skill.lower()
                flat_state = cat_prov_lookup.get(low) or flat_prev_map.get(low)
                if flat_state:
                    next_flat_map[low] = flat_state
            skill_prov["skills"] = next_flat_map
        elif "skills" in updates:
            # Propagate manual/user_confirmed status from flat skills back into matching categories.
            flat_map = skill_prov.get("skills", {})
            for cat in SKILL_CATEGORIES:
                cat_vals = {
                    str(v).strip().lower()
                    for v in (getattr(profile, cat, None) or [])
                    if str(v).strip()
                }
                cat_map = dict(skill_prov.get(cat, {}))
                for low in cat_vals:
                    flat_state = flat_map.get(low)
                    if flat_state in {"manual", "user_confirmed"} and cat_map.get(low) != "manual":
                        cat_map[low] = flat_state
                skill_prov[cat] = cat_map
        else:
            # Ensure confirmed_skills passed for flat/category skills sync across both.
            flat_map = dict(skill_prov.get("skills", {}))
            for cat in SKILL_CATEGORIES:
                for low, state in skill_prov.get(cat, {}).items():
                    if (
                        state in {"manual", "user_confirmed"}
                        and low in existing_cat_lowers["skills"]
                        and flat_map.get(low) != "manual"
                    ):
                        flat_map[low] = state
            if flat_map:
                skill_prov["skills"] = flat_map

        # Persist updated skill provenance in profile.links without overwriting link keys.
        final_links = dict(profile.links or {})
        final_links["_skill_provenance"] = skill_prov
        profile.links = final_links

        updated_detail_keys = sorted(
            [
                *updates.keys(),
                *(["confirmed_skills"] if confirmed_payload is not None else []),
                *(["skill_provenance"] if incoming_prov_payload else []),
            ]
        )
        await self._users.log_activity(
            user_id=user_id,
            action="profile.update",
            entity_type="candidate_profile",
            entity_id=str(profile.id),
            details={"updated_fields": updated_detail_keys},
        )
        await self._session.commit()
        await self._session.refresh(profile)
        return profile

"""Shared canonical identity, provenance classification, and category-safe matching helpers."""

import re
from difflib import SequenceMatcher
from typing import Any, Literal

ProvenanceKind = Literal[
    "manual",
    "manual_override",
    "resume",
    "legacy_resume_partial",
    "unknown",
]

LIST_FIELD_TO_KIND: dict[str, str] = {
    "education": "edu",
    "experience": "exp",
    "internship_experience": "exp",
    "projects": "proj",
    "certifications": "cert",
    "achievements": "ach",
}

_LEGAL_SUFFIX_TAIL_RE = re.compile(
    r"(?<=\S)(?:\s*,\s*|\s+)"
    r"(?:pvt\.?\s*ltd\.?|inc\.?|incorporated|llc|llp|"
    r"ltd\.?|limited|corp\.?|corporation|gmbh|plc)\.?[\s,]*$",
    re.I,
)
_EXAM_CODE_RE = re.compile(r"\(([A-Z0-9][A-Z0-9\-/]{2,15})\)", re.I)
_URL_SCHEME_RE = re.compile(r"^https?://(?:www\.)?", re.I)
_OPPOSING_ROLE_QUALIFIERS: frozenset[str] = frozenset(
    {
        "backend",
        "frontend",
        "front",
        "back",
        "fullstack",
        "full",
        "mobile",
        "ios",
        "android",
        "data",
        "ml",
        "ai",
        "devops",
        "sre",
        "qa",
        "test",
        "security",
        "cloud",
        "embedded",
        "hardware",
        "firmware",
        "junior",
        "jr",
        "senior",
        "sr",
        "staff",
        "principal",
        "intern",
        "internship",
        "i",
        "ii",
        "iii",
        "iv",
    }
)

_MONTH_MAP: dict[str, str] = {
    "jan": "01",
    "january": "01",
    "feb": "02",
    "february": "02",
    "mar": "03",
    "march": "03",
    "apr": "04",
    "april": "04",
    "may": "05",
    "jun": "06",
    "june": "06",
    "jul": "07",
    "july": "07",
    "aug": "08",
    "august": "08",
    "sep": "09",
    "sept": "09",
    "september": "09",
    "oct": "10",
    "october": "10",
    "nov": "11",
    "november": "11",
    "dec": "12",
    "december": "12",
}


def normalize_date_for_match(raw_value: object) -> str:
    """Normalize dates and ranges to a canonical YYYY-MM or YYYY token."""
    clean = " ".join(str(raw_value or "").strip().lower().split())
    if not clean:
        return ""
    if clean in {"present", "current", "ongoing"}:
        return "present"
    range_split = re.split(r"\s+[-–—]+\s+|\s*[–—]\s*|\s+to\s+", clean, maxsplit=1)
    if len(range_split) == 2 and re.search(r"\d{4}", range_split[0]):
        clean = range_split[0].strip()
    if ym_match := re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?", clean):
        return f"{ym_match.group(1)}-{int(ym_match.group(2)):02d}"
    if my_match := re.fullmatch(r"(\d{1,2})[-/](\d{4})", clean):
        return f"{my_match.group(2)}-{int(my_match.group(1)):02d}"
    if m_name := re.fullmatch(r"([a-z]+)\.?\s+(\d{4})", clean):
        month_num = _MONTH_MAP.get(m_name.group(1))
        if month_num:
            return f"{m_name.group(2)}-{month_num}"
    if year_only := re.fullmatch(r"((?:19|20)\d{2})", clean):
        return year_only.group(1)
    return clean


def normalize_date_range_token(raw_value: object) -> str:
    """Normalize a full date range string such as 'Jan 2024 - Mar 2024' to '2024-01|2024-03'."""
    clean = " ".join(str(raw_value or "").strip().lower().split())
    if not clean:
        return ""
    parts = re.split(r"\s+[-–—]+\s+|\s*[–—]\s*|\s+to\s+", clean, maxsplit=1)
    if len(parts) == 2:
        start = normalize_date_for_match(parts[0])
        end = normalize_date_for_match(parts[1])
        return f"{start}..{end}"
    return normalize_date_for_match(clean)


def canon_origin_text(val: object) -> str:
    raw = str(val or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9\s+#]+", " ", raw)
    return " ".join(cleaned.split())


def canon_company_text(val: object) -> str:
    candidate = str(val or "").strip(" \t\r\n,")
    while True:
        updated = _LEGAL_SUFFIX_TAIL_RE.sub("", candidate).strip(" \t\r\n,")
        if updated == candidate:
            break
        candidate = updated
    return canon_origin_text(candidate)


def canon_field_of_study_text(val: object) -> str:
    text = str(val or "").replace("&", " and ")
    return canon_origin_text(text)


def canon_degree_text(val: object) -> str:
    low = canon_origin_text(val)
    aliases = {
        "b tech": "bachelor of technology",
        "btech": "bachelor of technology",
        "b e": "bachelor of engineering",
        "m tech": "master of technology",
        "mtech": "master of technology",
        "m e": "master of engineering",
    }
    return aliases.get(low, low)


def extract_exam_code(name: object) -> str:
    match = _EXAM_CODE_RE.search(str(name or ""))
    if not match:
        return ""
    code = match.group(1).strip().lower()
    if any(ch.isdigit() for ch in code):
        return code
    return ""


def canon_project_link(url: object) -> str:
    raw = str(url or "").strip().lower().rstrip("/")
    if not raw:
        return ""
    return _URL_SCHEME_RE.sub("", raw)


def canon_technologies(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    tokens = sorted({canon_origin_text(v) for v in values if canon_origin_text(v)})
    return tokens


def compute_origin_key(section_kind: str, item: dict[str, Any]) -> str:
    """Compute a deterministic category-specific extraction identity key."""
    if section_kind == "exp":
        comp = canon_company_text(item.get("company"))
        role = canon_origin_text(item.get("role"))
        sdate = normalize_date_for_match(item.get("start_date"))
        return f"exp|{comp}|{role}|{sdate}"
    if section_kind == "edu":
        inst = canon_origin_text(item.get("institution"))
        deg = canon_degree_text(item.get("degree"))
        fos = canon_field_of_study_text(item.get("field_of_study"))
        gyear = str(item.get("graduation_year") or "")
        return f"edu|{inst}|{deg}|{fos}|{gyear}"
    if section_kind == "proj":
        name = canon_origin_text(item.get("name"))
        dates = normalize_date_range_token(item.get("dates"))
        techs = ",".join(canon_technologies(item.get("technologies")))
        link = canon_project_link(item.get("link"))
        return f"proj|{name}|{dates}|{techs}|{link}"
    if section_kind == "cert":
        name = canon_origin_text(item.get("name"))
        issuer = canon_origin_text(item.get("issuer"))
        year = canon_origin_text(item.get("year"))
        exam = extract_exam_code(item.get("name"))
        return f"cert|{name}|{issuer}|{year}|{exam}"
    if section_kind == "ach":
        return f"ach|{canon_origin_text(item.get('title'))}"
    return f"{section_kind}|{canon_origin_text(item)}"


def classify_record_provenance(item: dict[str, Any]) -> ProvenanceKind:
    """Classify a structured profile record according to documented legacy provenance policy.

    Policy:
    - 'manual' and 'manual_override': explicitly user-authored/verified -> protected.
    - 'resume': explicit sync_source='resume' or source_resume_id -> eligible for reconciliation.
    - 'legacy_resume_partial': pre-v2.1 extracted item carrying parser evidence_text or
      source_section without sync_source or source_resume_id -> eligible for reconciliation.
    - 'unknown': lacks explicit sync_source, source_resume_id, evidence_text, and source_section
      -> conservatively treated as user-maintained/protected so existing bullets and descriptions
      are never destructively overwritten.
    """
    sync_source = item.get("sync_source")
    if sync_source == "manual":
        return "manual"
    if sync_source == "manual_override":
        return "manual_override"
    if sync_source == "resume" or item.get("source_resume_id"):
        return "resume"
    if item.get("evidence_text") or item.get("source_section"):
        return "legacy_resume_partial"
    return "unknown"


def is_protected_profile_record(item: dict[str, Any]) -> bool:
    """Return True if a profile record must be preserved across resume re-uploads."""
    return classify_record_provenance(item) in {"manual", "manual_override", "unknown"}


def origin_name_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    return SequenceMatcher(None, left, right).ratio()


def _roles_compatible_for_typo_match(role_a: str, role_b: str) -> bool:
    if not role_a or not role_b:
        return False
    if role_a == role_b:
        return True
    toks_a = set(role_a.split())
    toks_b = set(role_b.split())
    diff_tokens = toks_a ^ toks_b
    if diff_tokens & _OPPOSING_ROLE_QUALIFIERS:
        return False
    union_len = len(toks_a | toks_b)
    jaccard = len(toks_a & toks_b) / union_len if union_len else 0.0
    return jaccard >= 0.5 and SequenceMatcher(None, role_a, role_b).ratio() >= 0.78


def _tech_overlap_ratio(techs_a: set[str], techs_b: set[str]) -> float:
    if not techs_a or not techs_b:
        return 0.0
    smaller = min(len(techs_a), len(techs_b))
    return len(techs_a & techs_b) / smaller


def _norm_evidence(item: dict[str, Any]) -> str:
    return " ".join(str(item.get("evidence_text") or "").strip().lower().split())


def records_match_for_reconciliation(
    section_kind: str, item_a: dict[str, Any], item_b: dict[str, Any]
) -> bool:
    """Category-specific strict identity check preventing accidental cross-entity merges."""
    if section_kind == "exp":
        comp_a = canon_company_text(item_a.get("company"))
        comp_b = canon_company_text(item_b.get("company"))
        role_a = canon_origin_text(item_a.get("role"))
        role_b = canon_origin_text(item_b.get("role"))
        if comp_a != comp_b or role_a != role_b:
            return False
        s_a = normalize_date_for_match(item_a.get("start_date"))
        s_b = normalize_date_for_match(item_b.get("start_date"))
        if s_a and s_b and s_a != s_b:
            return False
        e_a = normalize_date_for_match(item_a.get("end_date"))
        e_b = normalize_date_for_match(item_b.get("end_date"))
        return not (e_a and e_b and e_a != e_b)

    if section_kind == "edu":
        inst_a = canon_origin_text(item_a.get("institution"))
        inst_b = canon_origin_text(item_b.get("institution"))
        deg_a = canon_degree_text(item_a.get("degree"))
        deg_b = canon_degree_text(item_b.get("degree"))
        if inst_a != inst_b or deg_a != deg_b:
            return False
        fos_a = canon_field_of_study_text(item_a.get("field_of_study"))
        fos_b = canon_field_of_study_text(item_b.get("field_of_study"))
        if fos_a and fos_b and fos_a != fos_b:
            return False
        y_a = str(item_a.get("graduation_year") or "")
        y_b = str(item_b.get("graduation_year") or "")
        return not (y_a and y_b and y_a != y_b)

    if section_kind == "proj":
        name_a = canon_origin_text(item_a.get("name"))
        name_b = canon_origin_text(item_b.get("name"))
        if name_a != name_b:
            return False
        d_a = normalize_date_range_token(item_a.get("dates"))
        d_b = normalize_date_range_token(item_b.get("dates"))
        if d_a and d_b and d_a != d_b:
            return False
        link_a = canon_project_link(item_a.get("link"))
        link_b = canon_project_link(item_b.get("link"))
        return not (link_a and link_b and link_a != link_b)

    if section_kind == "cert":
        name_a = canon_origin_text(item_a.get("name"))
        name_b = canon_origin_text(item_b.get("name"))
        if name_a != name_b:
            return False
        iss_a = canon_origin_text(item_a.get("issuer"))
        iss_b = canon_origin_text(item_b.get("issuer"))
        if iss_a and iss_b and iss_a != iss_b:
            return False
        yr_a = canon_origin_text(item_a.get("year"))
        yr_b = canon_origin_text(item_b.get("year"))
        if yr_a and yr_b and yr_a != yr_b:
            return False
        ex_a = extract_exam_code(item_a.get("name"))
        ex_b = extract_exam_code(item_b.get("name"))
        if ex_a and ex_b and ex_a != ex_b:
            return False
        return not (
            bool(iss_a) != bool(iss_b)
            and not (yr_a and yr_a == yr_b)
            and not (ex_a and ex_a == ex_b)
        )

    if section_kind == "ach":
        return canon_origin_text(item_a.get("title")) == canon_origin_text(item_b.get("title"))

    return False


def _project_origin_parts(origin_key: str) -> tuple[str, str, set[str], str] | None:
    parts = origin_key.split("|")
    if parts[0] != "proj":
        return None
    if len(parts) == 2:
        return parts[1], "", set(), ""
    if len(parts) == 5:
        techs = {t for t in parts[3].split(",") if t}
        return parts[1], parts[2], techs, parts[4]
    return None


def _cert_origin_parts(origin_key: str) -> tuple[str, str, str, str] | None:
    parts = origin_key.split("|")
    if parts[0] != "cert":
        return None
    if len(parts) == 2:
        return parts[1], "", "", ""
    if len(parts) == 5:
        return parts[1], parts[2], parts[3], parts[4]
    return None


def matches_override_item(
    section_kind: str,
    existing_item: dict[str, Any],
    inc_item: dict[str, Any],
) -> bool:
    """Match incoming extraction items against an existing manual_override without cross-merging."""
    if existing_item.get("sync_source") != "manual_override":
        return False

    ex_ev = _norm_evidence(existing_item)
    inc_ev = _norm_evidence(inc_item)

    ex_origin = str(existing_item.get("origin_key") or "")
    inc_origin = str(inc_item.get("origin_key") or "")
    if ex_origin and inc_origin:
        if section_kind == "exp":
            ex_p = ex_origin.split("|")
            inc_p = inc_origin.split("|")
            if ex_p[0] == "exp" and inc_p[0] == "exp" and len(ex_p) == 4 and len(inc_p) == 4:
                _, ex_c, ex_r, ex_d = ex_p
                _, inc_c, inc_r, inc_d = inc_p
                dates_compatible = not ex_d or not inc_d or ex_d == inc_d
                if ex_c == inc_c and ex_r == inc_r and dates_compatible:
                    return True
                # Canonical employer mismatch (e.g., "Acme Labs" vs "Acme Labs Group" or
                # "Acme Systems" vs "Acme Solutions") must never merge without explicit
                # corroborating evidence (matching original extraction evidence text).
                if ex_c != inc_c:
                    return bool(ex_ev and inc_ev and ex_ev == inc_ev)
                if (
                    dates_compatible
                    and _roles_compatible_for_typo_match(ex_r, inc_r)
                    and ex_ev
                    and inc_ev
                    and ex_ev == inc_ev
                ):
                    return True

        elif section_kind == "proj":
            ex_proj = _project_origin_parts(ex_origin)
            inc_proj = _project_origin_parts(inc_origin)
            if ex_proj and inc_proj:
                ex_name, ex_dates, ex_techs, ex_link = ex_proj
                inc_name, inc_dates, inc_techs, inc_link = inc_proj
                if ex_dates and inc_dates and ex_dates != inc_dates:
                    return False
                if ex_link and inc_link and ex_link != inc_link:
                    return False
                if ex_name == inc_name:
                    return True
                corroborated = bool(
                    (ex_link and inc_link and ex_link == inc_link)
                    or (ex_ev and inc_ev and ex_ev == inc_ev)
                    or (
                        ex_dates
                        and inc_dates
                        and ex_dates == inc_dates
                        and _tech_overlap_ratio(ex_techs, inc_techs) >= 0.5
                    )
                )
                if corroborated and origin_name_similarity(ex_name, inc_name) >= 0.86:
                    return True

        elif section_kind == "cert":
            ex_cert = _cert_origin_parts(ex_origin)
            inc_cert = _cert_origin_parts(inc_origin)
            if ex_cert and inc_cert:
                ex_name, ex_iss, ex_yr, ex_code = ex_cert
                inc_name, inc_iss, inc_yr, inc_code = inc_cert
                if ex_iss and inc_iss and ex_iss != inc_iss:
                    return False
                if ex_yr and inc_yr and ex_yr != inc_yr:
                    return False
                if ex_code and inc_code and ex_code != inc_code:
                    return False
                if ex_name == inc_name:
                    return not (
                        bool(ex_iss) != bool(inc_iss)
                        and not (ex_yr and inc_yr and ex_yr == inc_yr)
                        and not (ex_code and inc_code and ex_code == inc_code)
                        and not (ex_ev and inc_ev and ex_ev == inc_ev)
                    )
                if (
                    ex_ev
                    and inc_ev
                    and ex_ev == inc_ev
                    and origin_name_similarity(ex_name, inc_name) >= 0.86
                ):
                    return True

        elif section_kind == "edu":
            ex_p = ex_origin.split("|")
            inc_p = inc_origin.split("|")
            if ex_p[0] == "edu" and inc_p[0] == "edu" and len(ex_p) == 5 and len(inc_p) == 5:
                _, ex_i, ex_deg, ex_fos, ex_y = ex_p
                _, inc_i, inc_deg, inc_fos, inc_y = inc_p
                if ex_fos and inc_fos and ex_fos != inc_fos:
                    return False
                if ex_y and inc_y and ex_y != inc_y:
                    return False
                if ex_i == inc_i and ex_deg == inc_deg:
                    return True
                if (
                    ex_deg == inc_deg
                    and ex_y
                    and inc_y
                    and ex_y == inc_y
                    and origin_name_similarity(ex_i, inc_i) >= 0.86
                    and (
                        (ex_fos and inc_fos and ex_fos == inc_fos)
                        or (ex_ev and inc_ev and ex_ev == inc_ev)
                    )
                ):
                    return True

        elif section_kind == "ach":
            ex_p = ex_origin.split("|")
            inc_p = inc_origin.split("|")
            if ex_p[0] == "ach" and inc_p[0] == "ach" and ex_p[1] == inc_p[1]:
                return True

    return bool(ex_ev and inc_ev and ex_ev == inc_ev)

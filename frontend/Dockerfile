FROM node:24-alpine AS builder
WORKDIR /app
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
COPY package.json package-lock.json* ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine AS runtime
ENV BACKEND_ORIGIN=http://backend:8000 \
    PORT=80 \
    NGINX_ENVSUBST_FILTER="^(BACKEND_ORIGIN|PORT)$"
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
# InvTrack Industrial web app: production image (static PWA + same-origin API proxy).
# Build: docker build -t invtrack-web ./frontend
# The API base URL is baked in at build time; the default "/api/v1" (same origin, proxied by
# nginx to the "api" service) is the recommended setup.

FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npx tsc -b && npx vite build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY invtrack_proxy.conf invtrack_headers.conf /etc/nginx/
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080

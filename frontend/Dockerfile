# InvTrack Industrial web app: production image (static PWA + same-origin API proxy).
# Build: docker build -t invtrack-web ./frontend
# The API base URL is baked in at build time; the default "/api/v1" (same origin, proxied by
# nginx to the "api" service) is the recommended setup.
#
# The app is built from source (src/) inside the container. If src/ is absent but a prebuilt
# dist/ is present (for example a machine that only has the build output), that build is
# served instead and a warning is printed. If neither exists, the build fails with a message.

FROM node:22-alpine AS build
WORKDIR /app
COPY . .
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN --mount=type=cache,target=/root/.npm \
    if [ -d src ]; then \
      npm ci --no-audit --no-fund && npx tsc -b && npx vite build; \
    elif [ -f dist/index.html ]; then \
      echo "WARNING: frontend/src not found; serving the prebuilt frontend/dist instead."; \
    else \
      echo "ERROR: frontend/src is missing (and there is no prebuilt dist/). Pull the complete repository." >&2; \
      exit 1; \
    fi

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY invtrack_proxy.conf invtrack_headers.conf /etc/nginx/
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080

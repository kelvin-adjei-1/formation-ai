FROM node:22.12.0-bookworm-slim AS build
WORKDIR /app
COPY apps/web/package*.json .
RUN npm ci
COPY apps/web/ .
RUN npm run build
FROM nginx:1.28-alpine
COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/web/browser /usr/share/nginx/html
EXPOSE 80

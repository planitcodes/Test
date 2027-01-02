FROM node:22-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY docker/allow.sh /docker-entrypoint.d/40-allow.sh
USER root
RUN chmod 755 /docker-entrypoint.d/40-allow.sh
USER 101
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8085

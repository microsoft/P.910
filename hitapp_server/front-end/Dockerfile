FROM nginx:stable-alpine


RUN apk add --no-cache shadow

RUN usermod -aG root nginx
COPY nginx.conf /etc/nginx/nginx.conf
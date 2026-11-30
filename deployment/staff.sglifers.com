server {
    listen 80;
    server_name staff.sglifers.com;

    access_log off;
    client_max_body_size 10m;

    location / {
        proxy_pass http://127.0.0.1:8084;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }
}
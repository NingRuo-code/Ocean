# Place alongside the existing read-only location / when promoting the AI release.
location = /api/ai/chat {
    limit_except POST { deny all; }
    client_max_body_size 48k;
    proxy_pass http://127.0.0.1:18310;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_read_timeout 110s;
}

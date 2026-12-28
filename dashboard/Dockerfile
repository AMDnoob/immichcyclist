FROM docker.io/library/python:3.13-slim
RUN pip install --no-cache-dir requests
ADD --checksum=sha256:84c65a256e50657896f54c33bd857b6849ebe94c817803be818bf32a3dde0b77 https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz /tmp/leaflet.tgz
ADD --checksum=sha256:0e61032b0f23f7f5202f24d9425b9d670b55066d8bcffb8b45e365b39bf7fe35 https://registry.npmjs.org/@fontsource-variable/overpass/-/overpass-6.0.1.tgz /tmp/font.tgz
ADD --checksum=sha256:032e7765f2ce00edaeafec23ff22bc3b77e42987c257da944cc585b452c05b97 https://registry.npmjs.org/world-atlas/-/world-atlas-2.0.2.tgz /tmp/world.tgz
RUN mkdir -p /web /tmp/a /tmp/b /tmp/c \
 && tar xzf /tmp/leaflet.tgz -C /tmp/a && tar xzf /tmp/font.tgz -C /tmp/b && tar xzf /tmp/world.tgz -C /tmp/c \
 && mv /tmp/a/package/dist /web/leaflet && rm -f /web/leaflet/*.map \
 && mv /tmp/b/package/files/overpass-latin-wght-normal.woff2 /web/overpass.woff2 \
 && mv /tmp/c/package/countries-50m.json /web/countries.json \
 && rm -rf /tmp/a /tmp/b /tmp/c /tmp/*.tgz
COPY index.html app.js /web/
COPY server.py /app/server.py
EXPOSE 3033
CMD ["python", "-u", "/app/server.py"]

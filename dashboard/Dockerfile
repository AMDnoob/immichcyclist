FROM docker.io/library/python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-droid-fallback && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir requests numpy pillow manifold3d==4.0.0 segno==1.6.6
ADD --checksum=sha256:84c65a256e50657896f54c33bd857b6849ebe94c817803be818bf32a3dde0b77 https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz /tmp/leaflet.tgz
ADD --checksum=sha256:0e61032b0f23f7f5202f24d9425b9d670b55066d8bcffb8b45e365b39bf7fe35 https://registry.npmjs.org/@fontsource-variable/overpass/-/overpass-6.0.1.tgz /tmp/font.tgz
ADD --checksum=sha256:032e7765f2ce00edaeafec23ff22bc3b77e42987c257da944cc585b452c05b97 https://registry.npmjs.org/world-atlas/-/world-atlas-2.0.2.tgz /tmp/world.tgz
ADD --checksum=sha256:6a831e501974e52888e996ef7f02dd6e4d964e469717f3171249a14049d8b8d9 https://registry.npmjs.org/three/-/three-0.188.0.tgz /tmp/three.tgz
RUN mkdir -p /web/three /tmp/a /tmp/b /tmp/c /tmp/d \
 && tar xzf /tmp/leaflet.tgz -C /tmp/a && tar xzf /tmp/font.tgz -C /tmp/b && tar xzf /tmp/world.tgz -C /tmp/c \
 && tar xzf /tmp/three.tgz -C /tmp/d package/build \
 && mv /tmp/a/package/dist /web/leaflet && rm -f /web/leaflet/*.map \
 && mv /tmp/b/package/files/overpass-latin-wght-normal.woff2 /web/overpass.woff2 \
 && mv /tmp/c/package/countries-50m.json /web/countries.json && mv /tmp/c/package/countries-10m.json /web/countries-10m.json \
 && mv /tmp/d/package/build/three.module.js /tmp/d/package/build/three.core.js /web/three/ \
 && rm -rf /tmp/a /tmp/b /tmp/c /tmp/d /tmp/*.tgz
ADD --checksum=sha256:2d036f53dedec578001c5c30c2959ee7d4eebc1306900fa4367c49929ec8f2d9 https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_lakes.geojson /web/lakes.geojson
ADD --checksum=sha256:bb854a900ecbd3b408df46d5e16e3e0f974ba55993f9d8b5c26e855273c0905a https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_rivers_lake_centerlines.geojson /web/rivers.geojson
RUN chmod 644 /web/*.geojson
COPY index.html app.js print.js print.css sharing.js share.html share.js /web/
COPY server.py prints.py shares.py friends.py landmarks.py /app/
EXPOSE 3033
CMD ["python", "-u", "/app/server.py"]

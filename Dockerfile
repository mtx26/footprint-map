# footprint-map image: the program and nothing else (standard library only), non-root.
# Built and published by the CI (.github/workflows/ci.yml) as ghcr.io/mtx26/footprint-map.
# Made to run with a read-only root file system: `watch` writes only in the folder it is given.
FROM python:3.13-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72
RUN useradd --system --uid 10005 --no-create-home --shell /usr/sbin/nologin footprint \
    && mkdir /state && chown footprint:footprint /state
COPY footprint_map /app/footprint_map
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER footprint
WORKDIR /tmp
ENTRYPOINT ["python", "-m", "footprint_map"]

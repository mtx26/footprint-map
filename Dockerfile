# footprint-map images: the program and nothing else (standard library only), non-root; and `look`, the same with the
# model that compares how two people look (`watch --look=/model/person.xml`).
# Built and published by the CI (.github/workflows/ci.yml) as ghcr.io/mtx26/footprint-map.
# Made to run with a read-only root file system: `watch` writes only in the folder it is given.
FROM python:3.13-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72 AS base
RUN useradd --system --uid 10005 --no-create-home --shell /usr/sbin/nologin footprint \
    && mkdir /state && chown footprint:footprint /state
COPY footprint_map /app/footprint_map
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER footprint
WORKDIR /tmp
ENTRYPOINT ["python", "-m", "footprint_map"]

FROM base AS look
USER root
# person-reidentification-retail-0286, Open Model Zoo, Apache 2.0.
ADD --chmod=644 --checksum=sha256:d9669dabfa73717a78da9e3b78374571e346cf1c9edf6cb5ff01ed296c878c30 https://storage.openvinotoolkit.org/repositories/open_model_zoo/2023.0/models_bin/1/person-reidentification-retail-0286/FP32/person-reidentification-retail-0286.xml /model/person.xml
ADD --chmod=644 --checksum=sha256:70c3a02efef82911fad69997894e978eea1a842792f9e2182ad36cb0cb1f01e6 https://storage.openvinotoolkit.org/repositories/open_model_zoo/2023.0/models_bin/1/person-reidentification-retail-0286/FP32/person-reidentification-retail-0286.bin /model/person.bin
# Only what reads this model on a processor is kept: no graphics card, no other format of model.
RUN chmod 755 /model && pip install --no-cache-dir --no-deps openvino==2026.5.1 numpy==2.5.5 pillow==13.0.0 \
    && cd "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/openvino/libs" \
    && rm -f cache.json libopenvino_intel_gpu* libopenvino_intel_npu* libopenvino_onnx* libopenvino_tensorflow* libopenvino_pytorch* \
        libopenvino_gguf* libopenvino_paddle* libopenvino_jax*
USER footprint
# The model runs with what is left: two crops of a drawn image, compared.
RUN ["python", "-c", "import io; from PIL import Image; from footprint_map.look import Look; k = Look('', '/model/person.xml'); i = Image.merge('RGB', (Image.linear_gradient('L'), Image.radial_gradient('L'), Image.new('L', (256, 256), 90))); b = io.BytesIO(); i.save(b, 'PNG'); v = [k.read(b.getvalue(), (x, 0, .5, 1)) for x in (0, .5)]; assert .99 < v[0] @ v[0] < 1.01 and v[0] @ v[1] < .99"]

# What is built when no target is asked for.
FROM base

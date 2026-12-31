# The machine that runs the workflows, with what GitHub's ubuntu-latest offers as far as these repositories need it.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install --yes --no-install-recommends ca-certificates curl git jq openssl \
 && rm -rf /var/lib/apt/lists/*

# A workflow finds uv only after the step setup-uv, as on GitHub.
RUN pip install --no-cache-dir uv \
 && mkdir /opt/setup-uv \
 && mv /usr/local/bin/uv /usr/local/bin/uvx /opt/setup-uv/

# The simulation has its own packages, so that no workflow uses them by accident.
RUN python -m venv /opt/chain \
 && /opt/chain/bin/pip install --no-cache-dir packaging pyyaml \
 && printf '#!/bin/sh\nexec /opt/chain/bin/python /chain/gh.py "$@"\n' > /usr/local/bin/gh \
 && chmod +x /usr/local/bin/gh \
 && git config --system safe.directory '*' \
 && git config --system init.defaultBranch main \
 && git config --system advice.detachedHead false

COPY *.py /chain/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["/opt/chain/bin/python"]

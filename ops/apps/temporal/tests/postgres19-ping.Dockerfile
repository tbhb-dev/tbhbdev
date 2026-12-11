# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

RUN pip --disable-pip-version-check --no-cache-dir install temporalio==1.20.0
WORKDIR /gate
COPY postgres19_ping.py .
USER 65534:65534
CMD ["python", "-m", "postgres19_ping"]

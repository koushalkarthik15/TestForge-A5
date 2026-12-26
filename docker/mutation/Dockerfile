FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159
COPY requirements.lock /opt/testforge/base-requirements.lock
ARG REQUIREMENTS=requirements.lock
COPY ${REQUIREMENTS} /opt/testforge/requirements.lock
RUN pip install --no-cache-dir -r /opt/testforge/requirements.lock
RUN useradd --uid 10001 --create-home runner
COPY bridge.py wrapper.py mutmut_bridge.py /opt/testforge/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 TZ=UTC PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
USER 10001:10001
WORKDIR /work
ENTRYPOINT ["sleep", "infinity"]

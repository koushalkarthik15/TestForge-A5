# Base is the retained Day 3 certified image, checked before building.
FROM testforge-mutation:day3-base
USER 0
COPY wheels /opt/testforge/evaluation-wheels
COPY requirements.lock /opt/testforge/evaluation-requirements.lock
RUN pip install --no-index --no-deps --require-hashes --find-links /opt/testforge/evaluation-wheels -r /opt/testforge/evaluation-requirements.lock
# Execute benchmark cases once, without running their performance repetitions.
ENV PYTEST_PLUGINS=pytest_benchmark.plugin PYTEST_ADDOPTS=--benchmark-disable
USER 10001:10001

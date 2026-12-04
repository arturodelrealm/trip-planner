# Image for the python-tools service: the stock Python image plus uv, so tasks do not
# install uv on every run. Project environments live in the python_venvs volume.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.7 /uv /usr/local/bin/uv

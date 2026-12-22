FROM python:3.13-slim-trixie

# lib32gcc-s1 and lib32stdc++6: SteamCMD is a 32-bit program.
# libarchive-tools: bsdtar, which unpacks zip, 7z, rar and tar mod archives.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl lib32gcc-s1 lib32stdc++6 libarchive-tools tini \
    && mkdir -p /opt/steamcmd \
    && curl -fsSL --proto '=https' https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz \
        | tar -xz -C /opt/steamcmd --no-same-owner \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY panel/ /app/panel/

# The volumes take over this ownership when Docker first creates them.
RUN groupadd --gid 1000 sdtd \
    && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /server/home --shell /usr/sbin/nologin sdtd \
    && install -d -o 1000 -g 1000 -m 0755 /data /server

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
USER 1000:1000

VOLUME ["/data", "/server"]
EXPOSE 26900/tcp 26900-26902/udp 8090/tcp

# Healthy means the panel answers. The game itself is supervised by the panel, and installing it
# can take a long time, so its state is deliberately not part of this check.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8090/healthz', timeout=4)"]

ENTRYPOINT ["tini", "--", "python", "-m", "panel"]

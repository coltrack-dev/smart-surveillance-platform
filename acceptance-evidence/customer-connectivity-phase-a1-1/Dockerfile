FROM ubuntu:26.04
RUN apt-get update -qq \
    && apt-get install -y --no-install-recommends gcc libc6-dev pkg-config libavformat-dev libavcodec-dev libavutil-dev ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
COPY secure_publisher.c /src/secure_publisher.c
RUN gcc -O2 -Wall -Wextra -Werror -o /usr/local/bin/secure-publisher /src/secure_publisher.c \
    $(pkg-config --cflags --libs libavformat libavcodec libavutil)
CMD ["sleep", "infinity"]

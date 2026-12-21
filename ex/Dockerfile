# syntax=docker/dockerfile:1.10

# Pin explicit non-floating versions; release pipelines may further pin by digest.
ARG ELIXIR_VERSION=1.20.5
ARG OTP_VERSION=28.5.0.10
ARG ALPINE_VERSION=3.21.9

FROM hexpm/elixir:${ELIXIR_VERSION}-erlang-${OTP_VERSION}-alpine-${ALPINE_VERSION} AS base

RUN apk add --no-cache build-base git

WORKDIR /app

RUN mix local.hex --force && mix local.rebar --force

FROM base AS deps

ARG TARGETARCH
ENV MIX_ENV=prod

COPY mix.exs mix.lock ./

RUN --mount=type=cache,id=hex-${TARGETARCH},target=/root/.hex,sharing=locked \
    mix deps.get --only prod && mix deps.compile

FROM deps AS test

ARG TARGETARCH
ENV MIX_ENV=test

RUN --mount=type=cache,id=hex-${TARGETARCH},target=/root/.hex,sharing=locked \
    mix deps.get && mix deps.compile

COPY .formatter.exs ./
COPY lib ./lib
COPY priv ./priv
COPY test ./test

# Default runs unit/domain tests; repo-root schema tests require mounting ../schemas.
CMD ["mix", "test"]

FROM deps AS dev

ARG TARGETARCH
ENV MIX_ENV=dev

RUN --mount=type=cache,id=hex-${TARGETARCH},target=/root/.hex,sharing=locked \
    mix deps.get && mix deps.compile

COPY .formatter.exs ./
COPY lib ./lib
COPY priv ./priv

CMD ["iex", "-S", "mix"]

FROM deps AS builder

ENV MIX_ENV=prod

COPY lib ./lib
COPY priv ./priv

RUN mix compile --warnings-as-errors && mix release

# Minimal musl runtime matching the Alpine builder's libc and providing POSIX /bin/sh
# required by the Mix release wrapper (/app/bin/tau).
FROM alpine:${ALPINE_VERSION} AS ship

WORKDIR /app

RUN apk add --no-cache libstdc++ openssl ncurses-libs \
  && addgroup -g 10001 -S tau && adduser -u 10001 -S tau -G tau \
  && chown 10001:10001 /app \
  && rm -rf /usr/bin/wget /sbin/apk /etc/apk /lib/apk /var/cache/apk

COPY --from=builder --chown=10001:10001 /app/_build/prod/rel/tau ./

ENV RELEASE_TMP=/tmp
USER 10001:10001
EXPOSE 4080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["/app/bin/tau", "rpc", "Node.self()"]

# Run schema migrations once as the admin role before starting the service:
#   DATABASE_URL=postgres://journal_admin:...@postgres:5432/tau_journal \
#     /app/bin/tau eval "Tau.Entrypoints.Journal.Release.migrate!()"
CMD ["/app/bin/tau", "start"]

# syntax=docker/dockerfile:1

ARG ELIXIR_VERSION=1.20.5
ARG OTP_VERSION=28.5.0.10
ARG ALPINE_VERSION=3.21.9

FROM hexpm/elixir:${ELIXIR_VERSION}-erlang-${OTP_VERSION}-alpine-${ALPINE_VERSION} AS builder

RUN apk add --no-cache build-base git

WORKDIR /app
ENV MIX_ENV=prod

RUN mix local.hex --force && mix local.rebar --force

COPY mix.exs mix.lock ./
RUN mix deps.get --only prod && mix deps.compile

COPY lib ./lib
RUN mix compile && mix release

FROM alpine:${ALPINE_VERSION} AS runner

RUN apk add --no-cache libstdc++ openssl ncurses-libs wget \
  && addgroup -S tau && adduser -S tau -G tau

WORKDIR /app
COPY --from=builder --chown=tau:tau /app/_build/prod/rel/tau ./

USER tau
EXPOSE 4080

# Run schema migrations once as the admin role before starting the service:
#   DATABASE_URL=postgres://journal_admin:...@postgres:5432/tau_journal \
#     /app/bin/tau eval "Tau.Entrypoints.Journal.Release.migrate!()"
CMD ["/app/bin/tau", "start"]

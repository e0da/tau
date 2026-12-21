variable "CACHE_FROM" {
  default = ""
}

variable "CACHE_TO" {
  default = ""
}

variable "IMAGE_TAG" {
  default = "tau-ex:local"
}

group "default" {
  targets = ["ex-ship"]
}

group "ci" {
  targets = ["ex-deps", "ex-test"]
}

group "ship" {
  targets = ["ex-ship"]
}

target "_ex_common" {
  context    = "ex"
  dockerfile = "Dockerfile"
  cache-from = CACHE_FROM != "" ? [CACHE_FROM] : []
  cache-to   = CACHE_TO != "" ? [CACHE_TO] : []
}

target "ex-deps" {
  inherits = ["_ex_common"]
  target   = "deps"
}

target "ex-test" {
  inherits = ["_ex_common"]
  target   = "test"
}

target "ex-dev" {
  inherits = ["_ex_common"]
  target   = "dev"
}

target "ex-ship" {
  inherits  = ["_ex_common"]
  target    = "ship"
  platforms = ["linux/amd64", "linux/arm64"]
  attest    = ["type=sbom", "type=provenance,mode=max"]
  tags      = [IMAGE_TAG]
}

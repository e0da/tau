package schemas

// accepts: an overlay adds a bus driver and makes it the default
architecture: ports: bus: {drivers: grpc: {owns: ["grpc"]}, default: "grpc"}

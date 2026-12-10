package schemas

// accepts: an overlay registers a new port and its driver
architecture: ports: calendar: {drivers: caldav: {owns: ["caldav"], uses: ["process"]}, default: "caldav"}

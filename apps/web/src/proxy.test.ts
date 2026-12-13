import { describe, expect, it } from "vitest";

import {
  apiRequestHeaders,
  CLIENT_IP_HEADER,
  SECRET_HEADER,
  visitorIp,
} from "./proxy";

describe("visitorIp", () => {
  it("prefers the platform address, then the first forwarded hop", () => {
    expect(
      visitorIp(
        new Headers({
          "x-real-ip": "203.0.113.7",
          "x-forwarded-for": "1.1.1.1",
        }),
      ),
    ).toBe("203.0.113.7");
    expect(
      visitorIp(new Headers({ "x-forwarded-for": "198.51.100.2, 10.0.0.1" })),
    ).toBe("198.51.100.2");
    expect(visitorIp(new Headers())).toBeNull();
  });
});

describe("apiRequestHeaders", () => {
  it("adds the visitor address with the shared secret", () => {
    const out = apiRequestHeaders(
      new Headers({ "x-real-ip": "203.0.113.7", cookie: "a=b" }),
      "s3cret",
    );
    expect(out.get(SECRET_HEADER)).toBe("s3cret");
    expect(out.get(CLIENT_IP_HEADER)).toBe("203.0.113.7");
    expect(out.get("cookie")).toBe("a=b");
  });

  it("drops values the browser tried to send", () => {
    const forged = new Headers({
      [SECRET_HEADER]: "guess",
      [CLIENT_IP_HEADER]: "1.2.3.4",
    });
    const out = apiRequestHeaders(forged, undefined);
    expect(out.get(SECRET_HEADER)).toBeNull();
    expect(out.get(CLIENT_IP_HEADER)).toBeNull();
  });
});

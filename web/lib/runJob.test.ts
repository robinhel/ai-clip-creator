import { describe, expect, it } from "vitest";
import { runBusy, shouldPoll } from "./runJob";

describe("runBusy", () => {
  it("är sant när körningen pågår eller ett jobb är satt", () => {
    expect(runBusy({ status: "running", job: null })).toBe(true);
    expect(runBusy({ status: "pending" })).toBe(true);
    expect(runBusy({ status: "done", job: "short-clips" })).toBe(true);
    expect(runBusy({ status: "done", job: null })).toBe(false);
    expect(runBusy({ status: "done" })).toBe(false);
    expect(runBusy(null)).toBe(false);
  });
});

describe("shouldPoll", () => {
  it("läser om så länge jobbet är satt, utan tidsgräns", () => {
    expect(shouldPoll({ status: "done", job: "short-clips" }, { finishing: false, waiting: false })).toBe(true);
  });
  it("läser om medan sidan väntar på att jobbet ska synas, och slutar när job är null", () => {
    expect(shouldPoll({ status: "done", job: null }, { finishing: false, waiting: true })).toBe(true);
    expect(shouldPoll({ status: "done", job: null }, { finishing: false, waiting: false })).toBe(false);
  });
  it("läser om under Make clips campaign-ready again", () => {
    expect(shouldPoll({ status: "done" }, { finishing: true, waiting: false })).toBe(true);
  });
});

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import poppins from "./poppinsWidths.json";
import { headlineCount, lineParts, SEAM_BOX, seamBox, seamSpan } from "./seam";

const LONG = "TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳";
const lines = (text: string) => seamBox(text)?.lines ?? [];

// Rubriken, storleken, raderna och rutans höjd. Samma lista som BOXES i tests_campaign/test_delad_skarm.py.
const BOXES: [string, number, string[], number][] = [
  ["What he did next 😳", 60, ["What he did next 😳"], 110],
  ["What RICH PEOPLE keep asking TJR for 😳", 60, ["What RICH PEOPLE", "keep asking TJR for 😳"], 180],
  ["TJR reveals how he got EXTRA TIPS at work 😳", 56, ["TJR reveals how he got", "EXTRA TIPS at work 😳"], 172],
  ["TJR reveals the one trick that got him EXTRA TIPS 😳", 48, ["TJR reveals the one trick", "that got him EXTRA TIPS 😳"], 152],
  ["What he did after losing EVERYTHING", 60, ["What he did after", "losing EVERYTHING"], 180],
  ["TJR reveals how he got EXTRA TIPS when he was working for DOORDASH 😳", 48, ["TJR reveals how he got", "EXTRA TIPS when he was", "working for DOORDASH 😳"], 208],
  ["Why RICH PEOPLE will never tell you how they made it 😳", 48, ["Why RICH PEOPLE", "will never tell you", "how they made it 😳"], 208],
];

describe("rubriken på skarven i split", () => {
  it.each(BOXES)("samma rader och storlek som servern: %s", (text, size, rows, height) => {
    expect(seamBox(text)).toMatchObject({ size, lines: rows, height });
  });

  it("storlek 60 när texten ryms på en eller två rader", () => {
    expect(SEAM_BOX.width - 2 * SEAM_BOX.padX).toBe(686);
    expect(seamBox("He made ONE choice")).toEqual({ lines: ["He made ONE choice"], size: 60, line: 70, width: 680, height: 110 });
    expect(seamBox("Why do RICH people ask for money? 😳")).toEqual({ lines: ["Why do RICH people", "ask for money? 😳"], size: 60, line: 70, width: 666, height: 180 });
  });

  it("krymper till den största storleken som ger två rader, annars tre rader i 48", () => {
    expect(seamBox("What he did after losing EVERYTHING again")).toMatchObject({ size: 56, line: 66, height: 172 });
    expect(seamBox(LONG)).toEqual({ lines: ["TJR reveals how he got", "EXTRA TIPS when doing", "DOORDASH 😳"], size: 48, line: 56, width: 614, height: 208 });
  });

  it("jämnar ut raderna när den sista är ett ensamt ord eller en emoji", () => {
    expect(lines("What happened to all MONEY")).toEqual(["What happened", "to all MONEY"]);
    expect(lines("He made ONE choice 😳")).toEqual(["He made ONE", "choice 😳"]);
  });

  it("texten skrivs som den är, med ett blanksteg mellan orden och högst två emoji", () => {
    expect(lines("  he   SAID\nno 😳 ")).toEqual(["he SAID no 😳"]);
    expect(lines("a 😳 b 😳 c 😳")).toEqual(["a 😳 b 😳 c"]);
    expect(seamBox("")).toBeNull();
    expect(seamBox("😳")).toBeNull(); // bara emoji ger ingen rubrik, som hook_clean
  });

  it("det som inte ryms på tre rader kortas med …, och ett för brett ord delas", () => {
    const long = lines("one two three four five ".repeat(8));
    expect(long).toHaveLength(3);
    expect(long[2].endsWith("…")).toBe(true);
    expect(lines("W".repeat(20)).join("")).toBe("W".repeat(20));
  });

  it("rutan har mitten på skarven", () => {
    const px = (text: string) => seamSpan(text)?.map((v) => Math.round(v * 1920));
    expect(px("He made ONE choice")).toEqual([905, 1015]);
    expect(px(LONG)).toEqual([856, 1064]);
    expect(seamSpan("")).toBeNull();
  });

  it("räknaren: 3 till 14 ord, 75 tecken och tre rader. Emoji är inget ord", () => {
    expect(headlineCount(LONG)).toEqual({ words: 10, chars: 55, problem: null });
    expect(headlineCount("One two")).toMatchObject({ words: 2, problem: "Use at least 3 words." });
    expect(headlineCount("a b c d e f g h i j k l m n")).toMatchObject({ words: 14, problem: null });
    expect(headlineCount("a b c d e f g h i j k l m n o").problem).toBe("Use at most 14 words.");
    expect(headlineCount(`a b ${"i".repeat(71)}`)).toMatchObject({ chars: 75, problem: null });
    expect(headlineCount(`a b ${"i".repeat(72)}`)).toMatchObject({ chars: 76, problem: "Use at most 75 characters." });
    expect(headlineCount("WWWWWWWWWW WWWWWWWWWW WWWWWWWWWW WWWWWWWWWW").problem).toBe("The text does not fit on three lines.");
  });

  it("delar raden så att varannan del är en emoji, som ritas i Notos bredd", () => {
    expect(lineParts("What he did next 😳")).toEqual(["What he did next ", "😳", ""]);
    expect(lineParts("😳 a 🔥b")).toEqual(["", "😳", " a ", "🔥", "b"]);
    expect(lineParts("no emoji")).toEqual(["no emoji"]);
  });

  it("teckenbredderna är samma som servern mäter med", () => {
    const server = JSON.parse(readFileSync(new URL("../../../campaign/fonts/widths.json", import.meta.url), "utf-8"));
    expect(poppins).toEqual(server["Poppins-Bold.ttf"]);
  });
});

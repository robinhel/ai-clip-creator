import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import poppins from "./poppinsWidths.json";
import { headlineCount, SEAM_BOX, seamLines, seamSpan } from "./seamHeadline";

describe("rubriken på skarven i split", () => {
  it("bryter raderna efter bredden i Poppins, högst 686 px text i rutan på 734", () => {
    expect(SEAM_BOX.width - 2 * SEAM_BOX.padX).toBe(686);
    expect(seamLines("TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳")).toEqual(["TJR reveals how he got", "EXTRA TIPS when doing", "DOORDASH 😳"]);
    expect(seamLines("Why do RICH people ask?")).toEqual(["Why do RICH people ask?"]);
  });

  it("versaler, blanksteg och emoji: texten skrivs som den är, med ett blanksteg mellan orden", () => {
    expect(seamLines("  he   SAID\nno 😳 ")).toEqual(["he SAID no 😳"]);
    expect(seamLines("")).toEqual([]);
    expect(seamLines("😳")).toEqual([]); // bara emoji ger ingen rubrik, som hook_clean
    expect(seamLines("a 😳 b 😳 c 😳")).toEqual(["a 😳 b 😳 c"]); // högst två emoji
  });

  it("det som inte ryms på tre rader kortas med …, och ett för brett ord delas", () => {
    const long = seamLines("one two three four five ".repeat(8));
    expect(long).toHaveLength(3);
    expect(long[2].endsWith("…")).toBe(true);
    expect(seamLines("W".repeat(20))).toEqual(["W".repeat(13), "W".repeat(7)]);
  });

  it("rutan växer med raderna, med mitten på skarven", () => {
    const px = (text: string) => seamSpan(text)!.map((v) => Math.round(v * 1920));
    expect(px("Why do RICH people ask?")).toEqual([913, 1007]);
    expect(px("TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳")).toEqual([855, 1065]);
    expect(seamSpan("")).toBeNull();
  });

  it("räknaren: 3 till 14 ord, 75 tecken och tre rader. Emoji är inget ord", () => {
    expect(headlineCount("TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳")).toEqual({ words: 10, chars: 55, problem: null });
    expect(headlineCount("One two")).toMatchObject({ words: 2, problem: "Use at least 3 words." });
    expect(headlineCount("a b c d e f g h i j k l m n")).toMatchObject({ words: 14, problem: null });
    expect(headlineCount("a b c d e f g h i j k l m n o").problem).toBe("Use at most 14 words.");
    expect(headlineCount(`a b ${"i".repeat(71)}`)).toMatchObject({ chars: 75, problem: null });
    expect(headlineCount(`a b ${"i".repeat(72)}`)).toMatchObject({ chars: 76, problem: "Use at most 75 characters." });
    expect(headlineCount("WWWWWWWWWW WWWWWWWWWW WWWWWWWWWW WWWWWWWWWW").problem).toBe("The text does not fit on three lines.");
  });

  it("teckenbredderna är samma som servern mäter med", () => {
    const server = JSON.parse(readFileSync(new URL("../../../campaign/fonts/widths.json", import.meta.url), "utf-8"));
    expect(poppins).toEqual(server["Poppins-Bold.ttf"]);
  });
});

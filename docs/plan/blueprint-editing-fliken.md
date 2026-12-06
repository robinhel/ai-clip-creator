# Blueprint: Editing-fliken i klippappen

5 december 2026, Robin

## Viktigt

Bygg editorn som ett recept i JSON med spår och lager, förhandsvisa i webbläsaren och rendera på servern med ffmpeg. Det är samma grund som de öppna CapCut-alternativen använder, men med appens egen rendering så att kampanjreglerna alltid gäller.

Undertexterna är kärnan: ordtider, en aktiv färg för ordet som sägs, stilmallar med förhandsvisning och stil per ord. Det som ingen annan editor har är en regelpanel som kontrollerar kampanjens regler medan man redigerar.

## Omfång

Med: tidslinje, spår och lager, undertext med stilar och ordtider, text, mallar, layout och flytt i bilden, nyckelbilder, ångra, säker zon, export och klippning i transkriptet.

Utanför: effekter och färgkorrigering, masker, AI-genererad video eller röst, inspelning, samarbete i realtid och mobilversion.

CapCut har bara studerats via offentliga hjälpsidor. Deras villkor (15 april 2026, avsnitt 5) förbjuder kopiering och dekompilering, så ingen kod, text, ikon eller bild från CapCut används.

## Öppna editorer som jämförts

- C1, [OpenCut classic](https://github.com/opencut-app/opencut-classic). Licens: MIT. Visning och export: Canvas i webbläsaren, export med mediabunny.
- C2, [OpenReel Video](https://github.com/Augani/openreel-video). Licens: MIT. Visning och export: Webbläsaren med mediabunny, ffmpeg på skrivbordet.
- C3, [Kimu](https://github.com/trykimu/videoeditor). Licens: AGPL-3.0. Visning och export: Remotion i webben, rendering på servern.
- C4, [designcombo react-video-editor](https://github.com/designcombo/react-video-editor). Licens: OpenVideo License. Visning och export: Pixi.js i webben, export med mediabunny.

## Röd tråd

- Q1, Projektets form. Valt upplägg: Spår med element. Varje element har start, längd, trim och egna inställningar. Förebild: C1 `timeline/types.ts`, C3 `app/schemas/timeline.ts`.
- Q2, Förhandsvisning. Valt upplägg: Video i webbläsaren med text och undertext ritade ovanpå. En exakt bildruta från servern när man trycker på en knapp. Förebild: C1, C4.
- Q3, Rendering. Valt upplägg: På servern med ffmpeg via `finish_clip`, inte i webbläsaren. Förebild: Egen design.
- Q4, Undertextdata. Valt upplägg: Rader med ord, varje ord med start och slut. Förebild: C2, appens `clip_NN.words.json`.
- Q5, Undertextstilar. Valt upplägg: Tre färger (sagda, aktiva, kommande ord), kontur, skugga, ruta bakom, versaler, färg på nyckelord. Förebild: C2 `SubtitleStyle`, C4 `constants/caption.ts`.
- Q6, Animationer. Valt upplägg: Markerat ord, ord för ord och karaoke först. Förebild: C2.
- Q7, Ord åt gången. Valt upplägg: Inställning för ord per sida, högst 2 rader. Förebild: C1 (3 ord), C4 (2 rader).
- Q8, Samma stil i renderingen. Valt upplägg: Receptet görs om till ASS som ffmpeg bränner in med libass. Appen gör redan så i `src/clipsmith/rendering/captions.py`. Förebild: Appen.
- Q9, Flytta i bilden. Valt upplägg: Handtag för flytt och skala, fästlinjer, redigera text direkt i bilden. Förebild: C1 `preview/components/`.
- Q10, Säker zon. Valt upplägg: Mask per plattform (TikTok, Reels, Shorts). Förebild: C1 `guides/definitions/platforms.tsx`.
- Q11, Ångra. Valt upplägg: Varje ändring är ett kommando. Större åtgärder blir ett steg. Förebild: C1 `commands/`, C2.
- Q12, Nyckelbilder. Valt upplägg: Börja med position, skala, rotation och genomskinlighet och fyra kurvor. Förebild: C3.
- Q13, Mallar. Valt upplägg: En sparad del av receptet med förhandsvisning. Förebild: C2, C4.
- Q14, Klippa i transkriptet. Valt upplägg: Strukna ord blir tidsintervall som tas bort. Utfyllnadsord och pauser hittas automatiskt. Allt blir ett steg att ångra. Förebild: C2 `captions/transcript.ts`.
- Q15, Tillstånd i webben. Valt upplägg: zustand. Förebild: C1, C2, C4.
- Q16, Kampanjens regler. Valt upplägg: API:t kontrollerar receptet mot `check_clip` och `headline_problems` vid varje ändring och visar grönt eller rött. Förebild: Egen design.

## Datamodell: receptet

Varje klipp i Editing har ett recept, `edit.json`, som är den enda sanningen. Webben läser och ändrar det, servern renderar från det.

```json
{
  "version": 3,
  "clip_id": 412,
  "source": { "vod": "work/2291/2291.mp4", "in": 3721.4, "out": 3768.9 },
  "format": { "width": 1080, "height": 1920, "fps": 30 },
  "layout": { "mode": "stacked", "webcam": [0.02, 0.70, 0.25, 0.28], "game": [0.0, 0.0, 1.0, 1.0] },
  "cuts": [ { "start": 12.30, "end": 13.10, "why": "ord" } ],
  "cold_open": null,
  "tracks": [
    { "id": "captions", "type": "captions", "preset": "gul-aktiv",
      "words_per_page": 3, "max_lines": 2, "animation": "word-highlight",
      "position": { "x": 0.5, "y": 0.70 },
      "style": { "font": "Montserrat", "size": 0.055, "spoken": "#FFFFFF",
                 "active": "#FFD400", "upcoming": "#FFFFFF", "stroke": "#000000",
                 "stroke_width": 0.006, "shadow": true, "uppercase": true },
      "words": [ { "text": "NEJ", "start": 0.00, "end": 0.21, "style": { "active": "#FF3B30", "scale": 1.3 } } ] },
    { "id": "rubrik", "type": "text", "role": "headline", "text": "Han trodde ingen såg",
      "start": 0, "end": 3.0, "transform": { "x": 0.5, "y": 0.12, "scale": 1, "rotate": 0 } },
    { "id": "kampanjtext", "type": "text", "role": "campaign_text", "text": "#ad @streamer" },
    { "id": "overlay", "type": "image", "role": "campaign_overlay", "src": "overlays/kampanj.png" }
  ]
}
```

### Regler som alltid gäller

- Tider är relativa till klippets in-punkt (element, ord och nyckelbilder).
- Positioner och storlekar är andelar av bilden (0 till 1).
- Intervallen i `cuts` överlappar aldrig och slås ihop när de rör vid varandra. Ord i ett borttaget intervall försvinner, och senare ord flyttas fram.
- Klippets längd efter klipp ligger inom kampanjens gränser, annars rött i regelpanelen.
- Element med `role` får ändras men aldrig tyst försvinna. Tas kampanjtext eller overlay bort blir det rött.
- Varje sparning höjer `version`, och renderingen sparar vilken version den gjordes från.
- En kort övertoning på några millisekunder vid varje klipp i ljudet tar bort klick.

## Skärmen

Uppdelningen följer de öppna editorerna och CapCut: verktyg till vänster, bilden i mitten, inställningar till höger och tidslinjen under.

- Översta raden: klippets namn, ångra och gör om, regelstatus och knappen Klar.
- Vänster panel: flikarna Transkript, Undertext, Text, Mallar och Layout.
- Mitten: klippet i 9:16. Klicka och dra, skala eller dubbelklicka för att skriva. Säker zon visas som en svag mask. En knapp hämtar en exakt bildruta från servern.
- Höger panel: inställningar för det som är markerat.
- Tidslinjen: ett spår per lager, ljudvåg och chattgraf under videospåret, strukna ord som grå luckor.

Transkriptfliken: aktivt ord markeras medan videon spelar. Markera ord och tryck Delete för att klippa bort dem. Knapparna "Ta bort utfyllnadsord" och "Korta pauser".

Undertextfliken: mallar som små rutor, med förhandsvisning när musen hålls över. Enskilda ord kan få egen färg och storlek. En knapp låter Claude föreslå nyckelord.

Regelpanelen: kampanjens regler i grönt eller rött, och viral-grundens råd i gult. Klick på en röd regel markerar det som bryter mot den. Klar är spärrad så länge något är rött.

Editing-fliken i kön: varje segment som ett kort med bild, längd, poäng och status (ej öppnad, påbörjad, renderar, klar). Klar skickar klippet direkt till Ready to post.

Kortkommandon: mellanslag spelar, S delar, Delete tar bort, Cmd+Z ångrar.

Typsnitt från start (Google Fonts, öppen licens): Montserrat (finns redan i `campaign/fonts/`), Poppins, Inter, Oswald, Anton, Bebas Neue, Luckiest Guy och Bangers. Undertexten använder i dag Arial, som byts mot Montserrat. Licensfilerna läggs bredvid typsnitten.

## Byggordning

1. Receptet och renderingen. `GET` och `PUT /campaign/clips/{id}/edit`, statusen `redigeras` och `finish_clip` som renderar från receptet.
2. Spelaren och tidslinjen. Video med lager ovanpå, spela och pausa, trim.
3. Undertexten. Ord från `clip_NN.words.json`, mallar, aktivt ord, ord per sida. Servern gör om stilen till ASS.
4. Transkriptet. Stryk ord, ta bort utfyllnadsord och pauser. Återanvänd `campaign/timemap.py`.
5. Bilden. Handtag, säker zon, kamerarutor, rubrikförslag och regelpanelen.
6. Ångra och kortkommandon.
7. Mallar och massåtgärder.
8. Version 2. Nyckelbilder, flera spår, musik, animerad text, B-roll och Claude via MCP.

### Musik i version 2

- Ett nytt spår av typen `music` i receptet: `{ "type": "music", "src": "musik/hype-03.mp3", "start": 0, "volume": 0.25, "duck": true }`.
- Biblioteket bygger på den befintliga mappen `musik/<kampanj>/` (se `musik/LAS-MIG.md`) och knappen Lägg till musik. Varje låt får stämning, BPM och licens sparad i en `musik/index.json`.
- `duck: true` sänker musiken när orden i `clip_NN.words.json` sägs. Det görs i ffmpeg med en volymkurva byggd från ordtiderna, eller med `sidechaincompress` mot röstspåret.
- Claude föreslår låt utifrån transkriptet och genren. Du väljer i Musik-fliken med förhandslyssning.
- Automatisk musik bara när kampanjens profil har `music: auto`. Avstängt från början.
- Regelpanelen ger rött om kampanjen förbjuder musik, och om en låt saknar sparad licens.

Test: med `duck: true` ligger musiken minst 12 dB lägre medan ord sägs än i pauserna.

## Acceptanstester

- [ ] Ett recept utan ändringar ger samma klipp som dagens finish, med samma längd på en bildruta när.
- [ ] Att stryka ett ord tar bort just det intervallet, klippet blir så mycket kortare och senare ord flyttas fram.
- [ ] Två intervall i `cuts` som rör vid varandra blir ett.
- [ ] Ångra efter "Ta bort utfyllnadsord" tar tillbaka alla ord i ett steg.
- [ ] Med 3 ord per sida visas aldrig fler än 3 ord och aldrig fler än 2 rader.
- [ ] Ett ord med egen färg har den färgen i den renderade bildrutan vid ordets tid.
- [ ] Samma recept renderat i 540×960 och 1080×1920 lägger texten på samma relativa plats.
- [ ] Text utanför säker zon ger rött, och Klar är spärrad.
- [ ] En borttagen obligatorisk kampanjtext ger rött.
- [ ] En rubrik som bryter mot `headline_problems` ger rött med samma fel som i dag.
- [ ] Webbens förhandsvisning och serverns bildruta ser likadana ut på fem testklipp.

## Licensnoter

- C1 och C2 (MIT): kod får kopieras om licenstexten följer med, till exempel i `THIRD_PARTY_NOTICES.md`.
- C4 (OpenVideo License): skriv koden själv, ta bara idéerna.
- C3 (AGPL-3.0): kopiera ingen kod.
- CapCut: inget kopieras.

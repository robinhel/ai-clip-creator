# Plan: ögonblickssök och klipp själv-läge

5 december 2026 · Robin

## Viktigt

Appen ska kunna stanna efter urvalet och visa ögonblicken, så att du väljer och klipper själv. Allt bygger på data som appen redan tar fram: kandidater, transkript med ord, chatt och ljud.

Ordningen är tre delar. Först en bättre momentfinder med sök och förklarad poäng. Sedan ett läge där du får ögonblicken som en lista. Sist en klippeditor för korta klipp, nästan som ett eget CapCut.

Grundregeln för editorn är att den sparar ett recept (in- och utpunkt, borttagna ord, rubrik, stil, layout). Appen renderar sedan receptet med samma finish-steg som i dag. Då gäller regelkontrollen även för klipp du gör för hand.

Detaljerna för editorn står i `blueprint-editing-fliken.md`.

## Del 1: en bättre momentfinder

Momentfindern är det som i dag tar fram kandidater (steg 6) och låter Claude välja (steg 8). Fem förbättringar, de billigaste först.

### 1. Sök efter ögonblick

Du skriver till exempel "rage", "clutch" eller "skrattar" och får träffar med tid och poäng. Det görs i två steg.

- Steg A, gratis: en vanlig textsökning i `transcript.json`, `chat.json`, `repliker.json` och `candidates.json`. Den hittar ord, emotes och `!clip`.
- Steg B, billigt: Claude Haiku tolkar frågan, lägger till liknande ord på svenska och engelska och rankar de 20 bästa träffarna.

Kampanjchatten i `campaign/chat.py` gör redan nästan detta. Sökningen återanvänder dess delar `INTERPRET` och `SEARCH`, men stannar innan klippningen.

### 2. Förklarad poäng

Varje ögonblick ska visa varför det fick sin poäng, till exempel "chatt ×4, Twitch-klipp med 1 200 visningar, hype-ord, högt ljud". Claudes fyra delbetyg från `picks.json` visas bredvid.

Signalerna finns redan i `candidates.json`. Men `_build_signal_breakdown` i `worker.py` delar i dag poängen lika mellan signalerna, så den måste rättas först.

### 3. Förslag på sökningar

När du öppnar sökfältet visas färdiga förslag per kampanj och spel. De tas från smaken, de virala klippen och dina godkända klipp. Om inget hittas föreslår appen andra ord.

### 4. Resultat som strömmar in

Ögonblicken ska dyka upp i listan medan körningen pågår, inte först när allt är klart. Kandidaterna sparas i en tabell direkt när de är framtagna, och Claudes betyg fylls på efter hand.

Samtidigt körs valanropen till Claude parallellt i stället för ett i taget.

### 5. Bilden i urvalet (senare)

I dag väljer appen mest utifrån ljud, text och chatt. Att skicka några bildrutor per kandidat till Claude fångar spelhändelser som ingen pratar om. Stödet finns redan som `llm.frames` i en config. Det slås på per kampanj när kostnaden är mätt.

## Del 2: klipp själv-läget

När du lägger in en video väljer du först vad appen ska göra. Sedan får du ögonblicken som en lista och bestämmer själv vad som blir klipp.

### Tre lägen vid start

- Gör klipp åt mig. Vad appen gör: Som i dag: urval, klippning, rubrik, kontroll. Var den stannar: I granskningskön.
- Visa ögonblicken. Vad appen gör: Tar fram och poängsätter ögonblicken med Claudes fulla urval. Var den stannar: I ögonblickslistan, inget renderas.
- Sök efter något. Vad appen gör: Du skriver vad du letar efter redan vid start. Var den stannar: I ögonblickslistan med bara träffarna.

Tekniskt blir det ett fält `mode` på `POST /campaign/runs`. I lägena utan klippning stannar `make_clips` före `cut_picks`, och körningen får en ny status, till exempel `ogonblick_klara`. Läget gäller alla källor från start: Twitch, länkar och egna filer.

### Ögonblickslistan

En ny sida för varje körning, till exempel `/runs/[id]/moments`. Varje rad visar tid i VOD:en och längd, poäng med förklaring, förslag på rubrik, en rad ur transkriptet och en förhandsvisning.

Förhandsvisningen spelas direkt ur original-VOD:en med range-förfrågningar, utan att något renderas. En lågupplöst kopia görs bara om det går segt.

Listan kan sorteras efter tid eller poäng och filtreras per signal. Sökfältet ligger överst. En tidslinje över hela VOD:en med chattgraf kommer i fas 4.

### Vad du kan göra med ögonblicken

- Klipp dessa: bocka i flera och låt appen göra dem med dagens väg (`cut_picks` och finish).
- Öppna i editorn: segmentet hamnar i Editing-fliken.
- Massåtgärder: välj layout, mall eller rubrikstil för alla valda på en gång.
- Avfärda: ta bort ett ögonblick ur listan.
- Lägg till eget: markera ett ställe själv om appen missat något.

Avfärdade och valda ögonblick går in i minnet, på samma sätt som nekade klipp gör i dag.

### Data

En ny tabell `moments` i `klippdata/klipp.db`: körning, start, slut, poäng, signaler, källa (auto, sök eller manuell) och status (ny, vald, klippt eller avfärdad).

## Del 3: Editing-fliken och klippeditorn

Editorn ska bli en riktig klippeditor för korta 9:16-klipp, nästan som ett eget CapCut. Se `blueprint-editing-fliken.md` för datamodell, skärm, byggordning och tester.

### Ny flik i kön: Editing

Kön får en ny flik först: Editing, To review, Ready to post, Submit och Posted.

- Ögonblicken du väljer hamnar i Editing som segment.
- Varje segment öppnas i editorn. Du kan dra ut det åt båda hållen, eftersom VOD:en finns kvar.
- När du trycker Klar renderas klippet, regelkontrollen körs och klippet går direkt till Ready to post om regelpanelen är grön.

Tekniskt blir det en ny status `redigeras` i klipploggen, före `renderad`. Städningen får inte radera en VOD så länge den har segment i Editing. Låset i `campaign/editor.py` behålls.

### Version 1

1. Trimma på en tidslinje med ljudvåg och chattgraf.
2. Klippa i transkriptet: stryk ord så försvinner de. Orden finns i `clip_NN.words.json`, och `campaign/timemap.py` kan redan ta bort tystnad och utfyllnadsord.
3. Rubrik med tre förslag från Claude eller egen text. `headline_problems` kontrollerar medan du skriver.
4. Undertextstil: mall, typsnitt, storlek, färg, markeringsfärg, kontur, skugga, animation och ord per sida. Texten kan skrivas om fritt och enskilda ord kan stylas.
5. Layout: välj läge (`stacked`, `center`, `webcam`, `fit`, `zoom`) och dra kamerarutan och spelrutan för hand. Rutorna sparas per streamer.
6. Textlager med position och tid.
7. Mallar som kan användas på flera klipp.

### Kampanjens text och overlay går att ändra

De läggs på automatiskt men är vanliga lager som går att ändra och flytta. Regelkontrollen varnar direkt om en obligatorisk text eller overlay tas bort eller ändras.

### UI-principer

- Allt syns och går att klicka på, både i bilden och på tidslinjen.
- Dra och släpp i stället för sifferfält.
- En regelpanel visar grönt eller rött per regel, och en rad visar vad appen gör just nu.
- Stilar förhandsvisas när musen hålls över dem.
- Säker zon syns som en svag mask.

### Version 2: mer som CapCut

1. Ångra och gör om, kortkommandon.
2. Zoom och panorering med nyckelbilder.
3. Flera spår för video, text och ljud.
4. Musik och ljudeffekter (se nedan).
5. Animerade textmallar och övergångar.
6. B-roll och bilder.
7. Claude kan ändra receptet via MCP, till exempel "gör undertexten gul och ta bort alla äh".

### Musik

- Eget bibliotek med fri musik (royalty-free, licens sparad per låt), märkt med stämning som hype, kaos eller lugn. Inga låtar från Spotify eller TikTok, eftersom de kan ge tystat ljud, blockerade klipp eller strikes.
- Automatisk sänkning (ducking): musiken går ner när någon pratar och upp i pauserna, så att streamerns röst alltid hörs.
- I editorn: välj låt, start och volym för hand. Claude kan föreslå en låt utifrån klippets stämning.
- Automatisk musik är ett val per kampanj (`music: auto` i profilen) och är avstängt från början. Det passar främst montage och klipp utan prat.
- Regelkontroll: om kampanjen förbjuder musik eller kräver originalljud blir det rött i regelpanelen.

## Viral-grunden: regler per genre

Varje kampanj ska utgå från en grund för vad som gör klipp i just dess genre virala.

### Tre lager

1. Det gemensamma gäller alla korta klipp: hook inom första sekunden, inga tomma pauser, tydlig undertext.
2. Genrens grund. FPS lever på en snabb kill och reaktionen efter. GTA lever på kaos och humor som byggs upp. Prat och reaktioner lever på en stark replik.
3. Kampanjens smak ligger överst och vinner om den säger emot grunden.

Varje kampanj får en genre i profilen, till exempel `genre: gta`. Börja med FPS, GTA och prat och reaktioner.

### Så byggs grunden

- Apify är huvudkällan. Hämta populära TikTok- och Shorts-klipp per genre med sökord och hashtags, till exempel `#valorant` och `#gta`.
- Content Rewards toppklipp och egna länkar läggs i samma samling och märks med genre. När du klistrar in en länk i webben föreslår Claude Haiku genre och eventuellt kampanj utifrån titel, spel och några bildrutor. Du trycker ok eller byter. Genre är förval.
- Varje klipp mäts med samma mätning som smaken använder i dag, och farten räknas mot liknande inlägg.
- En genre får regler först när den har minst 50 mätta klipp. Innan dess gäller bara det gemensamma lagret.
- Högst 8 regler per grund, och varje regel visar vilka mått den bygger på.
- Uppdateras en gång i veckan och sparas som filer, till exempel `smak/_grund/gta.md`.
- Apify räknas mot budgettaket, så antalet klipp per genre och vecka får ett tak.

### Var den används

- I urvalet: Claude får först grunden, sedan kampanjens smak och sist exemplen och minnet.
- I editorn: regelpanelen visar gula råd från grunden. Råden stoppar aldrig Klar.
- I lärorundan: en ny kampanj jämförs mot grunden innan den har 30 egna klipp.

### Hur vi vet att den hjälper

Kör urvalet med och utan grunden på samma VOD:er och jämför mot facit. Grunden behålls bara om träffarna blir fler.

## AI-motorn: abonnemanget först, API som reserv

Claude-anropen ska gå via Robins Claude-abonnemang i stället för API-nyckeln. I dag går urval, kalibrering, repliker, bildgranskning, smak och chattsökning via API:t, i `Brain.ask` (`campaign/brain.py`) och `AnthropicProvider` (`src/clipsmith/llm/anthropic_provider.py`).

### Regler

- Tillåtet: köra Claude Code CLI (`claude -p`) inloggad med Robins eget abonnemang, för eget bruk på hans dator.
- Inte tillåtet: plocka ut inloggningsnyckeln och anropa API:t med den, eller låta andra använda appen via abonnemanget.

### Så byggs det

1. Inställningen `KLIPP_AI_ENGINE` med värdena `abonnemang` (förval) och `api`.
2. `abonnemang` kör `claude -p` som underprocess, prompten på stdin, JSON-svar och val av modell.
3. Både `Brain.ask` och `AnthropicProvider` går via brytaren.
4. Bilder sparas som filer som `claude -p` får läsa.
5. Om `claude -p` ger fel eller gränsen är nådd går anropet till API:t. Budgettaket gäller bara API-delen.
6. Varje anrop loggas med motor och körnings-id i `usage`.

## Faser

1. Fas 0, förberedelse. Körnings-id i `usage` och kostnad per körning. Rätta `_build_signal_breakdown`. Brytaren för AI-motorn.
2. Fas 1, ögonblickslistan. Läget "Visa ögonblicken", tabellen `moments`, listsidan med förhandsvisning och "Klipp dessa".
3. Fas 2, sökningen och viral-grunden. Läget "Sök efter något", textsök plus Haiku-rankning, förklarad poäng, förslag på sökningar och genregrunder.
4. Fas 3, Editing-fliken och editorn version 1. Enligt blueprinten.
5. Fas 4, fart och massåtgärder. Mallar, massåtgärder, ögonblick som strömmar in, parallella valanrop och tidslinje med chattgraf.
6. Fas 5, editorn version 2 och resten. Bildrutor i urvalet, ansiktsföljande reframe (`face`), editorn version 2 och live-läget kopplat till listan.

Målen i `docs/klipp/BYGGPLAN.md` gäller: minst 7 av 10 träffar mot facit och under 5 minuters arbete per postat klipp.

## Beslut från 5 december

- Gränsen i abonnemanget planeras inte. Tar den slut går appen över till API-nyckeln eller väntar.
- Ögonblicken visas som lista i fas 1 och som tidslinje med chattgraf i fas 4.
- Förhandsvisningen spelas ur original-VOD:en. Lågupplöst kopia bara om det går segt.
- Klipp från editorn går direkt till Ready to post när regelpanelen är grön.
- Läget gäller alla källor från start.
- "Visa ögonblicken" kör Claudes fulla urval.

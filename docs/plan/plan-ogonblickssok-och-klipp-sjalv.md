# Plan: ögonblickssök och klipp själv-läge

5 december 2026, Robin

## Viktigt

Appen ska kunna stanna efter urvalet och visa ögonblicken, så att du väljer och klipper själv. Allt bygger på data som appen redan tar fram: kandidater, transkript med ord, chatt och ljud.

Planen följer fyra fokus: välja bättre kampanjer, skapa bättre klipp, posta mer och vara konsekventa. Storytelling är huvudfokus för klippen, och editorn för att klippa själv kommer sist.

Grundregeln för editorn är att den sparar ett recept (in- och utpunkt, borttagna ord, rubrik, stil, layout). Appen renderar sedan receptet med samma finish-steg som i dag. Då gäller regelkontrollen även för klipp du gör för hand.

Detaljerna för editorn står i `blueprint-editing-fliken.md`.

## Våra fyra fokus framöver

Välja bättre kampanjer, skapa bättre klipp, posta mer och vara konsekventa. Allt i planen ska hjälpa minst ett av dem, och faserna är ordnade efter dem.

- Välja bättre kampanjer. Delar i planen: Kampanjbetyget med fem frågor, delen Kreatören, lifestyle-kampanjer.
- Skapa bättre klipp. Delar i planen: Storytelling, hooken, förändringsbågen, viral-grunden per genre, momentfindern.
- Posta mer. Delar i planen: Kanalpaket, ompostning till TikTok och Instagram, massåtgärder, vinnar-läget, AI via abonnemanget.
- Vara konsekventa. Delar i planen: Ett klipp om dagen per kanal, postningsplanen, uppvärmning, startsidan "Idag".

Editorn där man klipper för hand hjälper främst med bättre klipp för vinnarna. Den ökar inte volymen eller hur jämnt det postas, så den kommer senare i ordningen.

## Huvudfokus: storytelling

Varje klipp ska berätta en liten historia som en främling förstår utan att ha sett streamen. Storytelling binder ihop hooken, förändringsbågen och frågan om kreatören berättar historier.

### Klippets form

1. Hook (0 till 2 sekunder): rubrik, första bild och första ljud som gör tittaren nyfiken.
2. Upplägg: precis så mycket sammanhang att man förstår vad som står på spel.
3. Spänning: något byggs upp, till exempel ett försök, ett gräl eller en nedräkning.
4. Payoff: vändningen, reaktionen eller skrattet.
5. Slut direkt efter payoff, utan utdraget efterprat.

Om upplägget är långt används cold open: en glimt av payoff först, sedan upplägget och till sist hela payoff.

Alla tre delarna måste finnas. Hooken fångar uppmärksamheten, historien håller kvar tittaren och payoff ger ett skäl att se klart. Saknas en av dem blir klippet mycket sämre. Därför betygsätter Claude hook, historia och payoff var för sig, och berättelsebetyget blir det svagaste av de tre, inte medelvärdet. Ett klipp utan payoff kan inte räddas av en bra hook.

### Så styr det appen

- Urvalet: delbetyget berättelse väger tyngst. Det frågar om klippet har hook, upplägg, spänning och payoff, och om en främling förstår det. Båge och hook är delar av samma bedömning.
- Start och slut: Claude sätter gränserna efter historien, inom kampanjens gränser för längd.
- Rubriken: ger det sammanhang som klippet saknar, till exempel vem, vad eller varför det spelar roll.
- Undertexten: bär historien när ljudet är av, så nyckelorden lyfts fram.
- Editorn: transkriptfliken visar hook, upplägg, spänning och payoff som färgade områden, så att det syns var historien tappar fart.
- Kampanjbetyget: frågan "Berättar hen historier?" i delen Kreatören får störst vikt av de fyra.

## Fokus: enkel att använda i hög volym

Appen ska göra det lätt att massproducera bra klipp. Den har redan ett smartare urval än WayinVideo, men den är byggd för en utvecklare. Kampanjer ställs in i YAML-filer i `profiles/` och config-filer, och många funktioner nås bara via kommandon.

- Det som gör WayinVideo bra: Enkel att börja med. Hos oss i dag: Kampanjer och profiler är YAML-filer. Fokus: En guide: klistra in en Content Rewards-länk, och appen fyller i regler, overlay och genre som du bara bekräftar.
- Det som gör WayinVideo bra: Enkel redigering. Hos oss i dag: Redigeraren kan trimma och byta rubrik. Fokus: Editing-fliken med version 1 av editorn.
- Det som gör WayinVideo bra: Automatisk undertext. Hos oss i dag: Finns, med karaoke per ord. Fokus: Fler stilar och mallar som väljs en gång per kampanj.
- Det som gör WayinVideo bra: Automatiska overlays och grafik. Hos oss i dag: Kampanjens overlay och rubrik läggs på. Fokus: Mallar per kampanj som används på alla klipp.
- Det som gör WayinVideo bra: Snabbar upp upprepade uppgifter. Hos oss i dag: Det finns en hjälp för att skicka in klipp, men många steg görs ett klipp i taget. Fokus: Automatisera eller förbered stegen så att de blir ett klick.
- Det som gör WayinVideo bra: Gör hög volym lättare. Hos oss i dag: Webben saknar massåtgärder i kön. Fokus: Massåtgärder: godkänn, schemalägg och skicka in många på en gång.
- Det som gör WayinVideo bra: Låter dig fokusera på att producera. Hos oss i dag: Mycket finns på olika sidor. Fokus: En startsida "Idag" med kön, vinnare, vad som ska skickas in och dagens mål.

### Principer

- Automatiskt som standard, kontroll när du vill. Varje steg har ett bra förval, och avancerade val ligger under "Mer".
- Inga YAML-filer eller kommandon i vardagen. Allt som behövs till vardags går att göra i webben.
- Ett klick för det du gör varje dag. Det som görs fler än tre gånger om dagen får en knapp eller sker av sig självt.
- Visa alltid nästa steg. Varje sida säger vad som väntar på dig.

De här punkterna går före editorns version 2. En enkel app med hög volym ger mer än fler effekter i editorn.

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

Listan kan sorteras efter tid eller poäng och filtreras per signal. Sökfältet ligger överst. En tidslinje över hela VOD:en med chattgraf kommer senare, i fas 6 eller 7.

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

- Bygg vidare på mappen `musik/<kampanj>/` och knappen Lägg till musik på Egna videor, som redan finns. Bara fri musik (royalty-free, licens sparad per låt), märkt med stämning som hype, kaos eller lugn. Inga låtar från Spotify eller TikTok, eftersom de kan ge tystat ljud, blockerade klipp eller strikes.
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

Varje kampanj får en genre i profilen, till exempel `genre: gta`. Börja med IRL och lifestyle, FPS, GTA och prat och reaktioner.

### Kärnan i det gemensamma lagret: förändringsbågen

Ett klipp ska visa en förändring från ett läge till ett annat. Tittaren blir investerad i resan, det ger känsla, och känsla ger uppmärksamhet. I ett Twitch-klipp sker hela resan på 15 till 60 sekunder.

- Underläge till comeback. Exempel i ett Twitch-klipp: 1 mot 4, ingen tror på det, clutch.
- Kaxig till fail. Exempel i ett Twitch-klipp: "Det här är lätt" och sedan dör han direkt.
- Lugn till kaos. Exempel i ett Twitch-klipp: En vanlig körning i GTA som spinner helt ur kontroll.
- Frustration till genombrott. Exempel i ett Twitch-klipp: Tionde försöket på en boss som till slut går.
- Förväntan till chock. Exempel i ett Twitch-klipp: En jumpscare eller oväntad vändning.

### Så används bågen i appen

- I urvalet: Claude får ett nytt delbetyg, `bage`, som mäter om ett tydligt före och efter syns och hörs i klippet. Signaler som hjälper är en tyst chatt som exploderar, ljud som går från lågt till högt och repliker som byter ton.
- I start och slut: klippet börjar så tidigt att före-läget syns och slutar direkt efter efter-läget.
- I hooken: rubriken visar före-läget eller retar efter-läget, till exempel "Han var säker på att han skulle vinna". Cold open kan visa efter-läget först.
- I serier: längre resor, som en streamers väg från sämst till bäst i ett spel, kan bli flera klipp med samma tråd, till exempel "dag 1 mot dag 30".
- I editorn: regelpanelen ger ett gult råd när klippet saknar före-läget eller slutar innan efter-läget.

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

## Hooken: de första sekunderna avgör

Tittaren bestämmer nästan direkt om klippet är värt att se. Bra redigering kan göra ett bra klipp bättre, men kan inte få någon att bry sig om tråkigt innehåll. Hooken är därför mer än rubriken: den är rubriken, första bilden och det första som sägs eller hörs.

- Rubriken. Krav: Läsbar på under en sekund, 3 till 7 ord, högst 40 tecken, visar före-läget eller retar efter-läget. Finns i dag: Ja, reglerna i `headline_problems`.
- Första bilden. Krav: Något rör sig eller händer, och det syns vad som står på spel. Finns i dag: Delvis, via cold open.
- Första ljudet. Krav: En replik, en reaktion eller ett högt ljud inom de första 1 till 2 sekunderna, aldrig tystnad. Finns i dag: Nej.

- Startpunkten: när Claude sätter start måste något hända inom 2 sekunder. Tystnad och tomt prat i början klipps bort automatiskt med `campaign/timemap.py`.
- Nytt delbetyg: Claude betygsätter de första 3 sekunderna för sig, utifrån transkript, ljudnivå och bildbyten. Ett svagt betyg ger först en ny startpunkt eller cold open, och räcker inte det sjunker klippets betyg.
- I editorn: gult råd när de första 2 sekunderna är tysta eller rubriken är för lång för att läsas på en sekund.
- I vinnar-läget: varianterna av ett vinnande klipp testar olika hooks.
- Innehållet går före redigeringen: tid i editorn läggs på klipp med högt betyg eller som redan tar fart.

## Volym: gyllene klipp hittas, de förutsägs inte

Målet är inte ett viralt klipp, utan tillräckligt många klipp för att hitta ett. Ingen vet vad som blir viralt. Fler klipp ger fler chanser och mer data, och mer data ger bättre beslut.

Det automatiska läget står för volymen. Editorn används främst på de klipp som redan visar att de tar fart.

### Vinnar-läget

1. Posta brett: "Gör klipp åt mig" körs på varje VOD, och alla klipp som klarar regelkontrollen postas.
2. Mät tidigt: farten (nya visningar per timme) jämförs med kampanjens median efter 1 till 3 timmar, med samma mätning som den virala samlingen använder.
3. Satsa på vinnarna: ett klipp som går klart snabbare än medianen hamnar i Editing som vinnare. Där görs 2 till 3 varianter med annan hook, längd eller cold open, med verktyg som redan finns (`make_version`, `suggest_variant`).
4. Sprid varianterna till andra konton och plattformar, inom kampanjens regler.

### Data från varje klipp

Varje postat klipp sparar genre, båge, hooktyp, längd, cold open, tid för postning och konto. Då kan lärorundan se vilka egenskaper som oftast ger vinnare, och gränsen på 30 klipp med visningar nås snabbare.

### Gränser för volymen

- Kvaliteten får inte bli för låg. Regelkontrollen och ett lägsta betyg från Claude gäller fortfarande.
- Kampanjens tak för antal inlägg per konto och dag respekteras alltid.
- Nästan likadana klipp på samma konto undviks, eftersom plattformarna kan straffa dubbletter.

## Postningsstrategin

En stark lifestyle-kampanj, 3 till 4 YouTube-kanaler med ett klipp om dagen var, och samma klipp postas sedan om på TikTok och Instagram. Det ger 3 till 4 nya klipp om dagen och 9 till 12 inlägg, utan extra arbete per klipp.

### Varför

- Lifestyle: IRL-innehåll ger fler tillfällen att klippa, håller sig fräscht och är lättare att skala än ett enda spel. IRL-streams på Twitch och Kick passar appens urval, eftersom chatt och ljud finns där också.
- YouTube Shorts först: bäst algoritm för att bli upptäckt och lättast att växa från noll.
- 3 till 4 kanaler per kampanj: mer data, fler hooks testade och mindre beroende av ett enda konto.
- Ett klipp om dagen per kanal: jämnt, hanterbart och lätt att hålla i längden. YouTube straffar spam.
- Samma klipp till TikTok och Instagram: gratis räckvidd hos en annan publik.

### Kanalpaket

Varje kampanj får 3 till 4 kanalpaket. Ett paket är en YouTube-kanal plus ett TikTok-konto och ett Instagram-konto. Ett klipp postas först på YouTube och sedan i samma paket på TikTok och Instagram.

- Olika klipp i olika paket. Samma klipp på flera YouTube-kanaler kan räknas som dubbletter. Paketen får olika klipp, eller olika varianter av ett vinnande klipp med annan hook.
- Ett hårt tak på 1 klipp om dagen per YouTube-kanal, som går att ändra per kampanj.
- Spridda tider: kanalerna postar inte samtidigt.
- Text per plattform: rubrik, beskrivning och hashtags anpassas för YouTube, TikTok och Instagram.
- Kampanjens regler gäller först: om kampanjen begränsar antal konton, plattformar eller ompostning följer appen det.

### Uppvärmning av nya konton

- YouTube Shorts. Uppvärmning: Nästan ingen. Postar från: Dag 1.
- TikTok. Uppvärmning: Ungefär 1 dag. Postar från: Dag 2.
- Instagram. Uppvärmning: Ungefär 5 dagar. Postar från: Dag 6.

- Varje konto får ett startdatum och statusen värms upp eller redo.
- Postningsplanen hoppar över konton som värms upp. Ett nytt kanalpaket postar först bara på YouTube, sedan även på TikTok och till sist på Instagram.
- Startsidan "Idag" påminner om vilka konton som värms upp och när de blir redo.
- Själva uppvärmningen görs för hand. Appen automatiserar inte gillningar, följningar eller scrollning, eftersom det bryter mot plattformarnas regler och kan få kontot avstängt.

### Postningsplanen i appen

1. Varje morgon väljer appen dagens klipp ur kön, ett per kanalpaket, med högst betyg först och vinnar-varianter före nya klipp.
2. Schemat fylls automatiskt: YouTube först, TikTok och Instagram några timmar senare.
3. Startsidan "Idag" visar vad som postas, vad som väntar på ett ja och vilka inlägg som ska skickas in på Whop.
4. Varje inlägg skickas in separat på Whop med hjälpen som redan finns.

Genren IRL och lifestyle läggs till bland de första genrerna i viral-grunden.

## Kampanjbetyget: fem frågor

Innan vi väljer en kampanj ska betyget i `campaign/scout_score.py` svara på fem frågor: presterar kreatörens innehåll redan, är kreatören intressant, räcker budgeten länge nog, är betalningen rimlig, och går moderatorerna att lita på? En bra kreatör med medelstor budget slår en tråkig kreatör med stor budget.

### 1. Finns det redan innehåll som presterar?

Delen Visningar svarar redan på detta, med medianen av de 10 bästa klippens visningar från kanalens Twitch-klipp och kampanjens klipp på Content Rewards (`campaign/content_views.py`).

- Ny tredje källa: andra klippares TikTok- och Shorts-klipp av samma streamer, hämtade via Apify. De visar att tittare redan tittar på korta klipp av just den personen.
- Minst 5 klipp krävs fortfarande för att visa ett mönster.

### 2. Är kreatören intressant?

En ny del, Kreatören. Claude bedömer fyra frågor utifrån transkript av kanalens 5 bästa Twitch-klipp, deras titlar och chattens reaktioner.

- Berättar hen historier? Vad Claude letar efter: Prat med början, mitt och slut, inte bara reaktioner.
- Har hen upplevelser? Vad Claude letar efter: Varierat innehåll, händelser, IRL, saker som händer runt hen.
- Skapar hen känslor? Vad Claude letar efter: Starka reaktioner, skratt, ilska, chock, och tydliga förändringsbågar.
- Håller hen kvar uppmärksamheten? Vad Claude letar efter: Tätt prat, få tomma pauser, hög energi genom hela klippet.

- Varje fråga ger poäng med en kort motivering som syns i scoutens lista.
- Bedömningen körs bara för kampanjer som klarar filtren och har minst 50 poäng utan delen, och sparas per kreatör i 30 dagar.
- Robin kan rätta poängen för en kreatör, och rättelsen vinner.

### 3. Räcker budgeten, och är den lagom stor?

Det tar veckor att bygga ett konto, lära sig kreatörens innehåll och få utdelning på arbetet. I dag ger delen Budgeten räcker full poäng redan vid 7 dagar kvar, och utan prognos räcker 1 000 dollar kvar. Det är för kort.

- Längd: full poäng först vid 21 dagar kvar, med en kurva som ger mest för de första dagarna.
- Under 3 dagar kvar sorteras kampanjen bort, om det inte redan finns konton igång för samma kreatör.
- Utan prognos jämförs dollar kvar med hur fort kampanjer brukar förbrukas, i stället för en fast gräns.
- Bonus för återkommande kreatörer som har haft kampanjer förut, eftersom kontot kan användas igen.
- Storlek: sweet spot är 10 000 till 20 000 dollar i total budget och ger full poäng. Under 1 000 dollar ger inga poäng. Mellan 1 000 och 10 000 dollar stiger poängen. Över 20 000 dollar sjunker den lite, eftersom stora budgetar lockar fler klippare, men aldrig under tre fjärdedelar.
- Storleken är bara 4 poäng, så den kan aldrig väga upp en tråkig kreatör.

### 4. Är betalningen rimlig?

En RPM på 1 till 3 dollar per 1 000 visningar räcker. Vi jagar inte högsta möjliga RPM.

- Full poäng från 1 dollar per 1 000 efter avgift, i Robins land.
- Under 0,50 dollar ger inga poäng, och mellan 0,50 och 1 dollar stiger poängen.
- Över 3 dollar ger inga extra poäng. I dag ger delen full poäng först vid dubbla marknadsmedianen.
- Max payout per klipp får mindre vikt, eftersom den också belönar att jaga stora utbetalningar.

### 5. Går moderatorerna att lita på?

Ett bra moderatorteam är konsekvent, tydligt och lätt att jobba med. Ett dåligt ger slumpmässiga avstängningar, nekade utbetalningar och regler som ändras varje vecka. Delen Bevis på utbetalning byggs därför ut till delen Pålitlighet.

- Regler som ändras: scouten sparar kampanjens regler vid varje hämtning och räknar hur ofta de ändras. Många ändringar på kort tid ger minuspoäng.
- Omdömen: arrangörens betyg och antal omdömen på Whop, om de går att läsa.
- Egen erfarenhet väger tyngst: appen sparar per arrangör hur många inskickade klipp som godkändes, nekades eller inte betalades, och om Robin har blivit avstängd. En avstängning eller nekad utbetalning utan skäl gör att arrangörens nya kampanjer flaggas.
- Tydlighet: tydliga regler ger plus, vaga krav som "high quality only" utan förklaring ger minus.

### Förslag på nya vikter (Robin bekräftar)

- Visningar. I dag: 40. Förslag: 30.
- Kreatören. I dag: 0. Förslag: 20.
- Budgeten (8 längd, 4 storlek). I dag: 8. Förslag: 12.
- Pålitlighet (utbetalning och moderatorer). I dag: 5. Förslag: 8.
- Källan. I dag: 8. Förslag: 8.
- Chans att nå minimum. I dag: 10. Förslag: 6.
- Färskhet och konkurrens. I dag: 12. Förslag: 6.
- Betalning. I dag: 5. Förslag: 5.
- Max payout. I dag: 10. Förslag: 3.
- Krångel. I dag: 2. Förslag: 2.
- Summa. I dag: 100. Förslag: 100.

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

Ordningen följer de fyra fokusen: först bättre kampanjer och klipp, sedan mer innehåll och konsekvens, och editorn sist.

1. Fas 0, förberedelse. Körnings-id i `usage` och kostnad per körning. Rätta `_build_signal_breakdown`. Brytaren för AI-motorn så att körningarna går via abonnemanget.
2. Fas 1, bättre kampanjer. Kampanjbetyget med fem frågor, delen Kreatören, Pålitlighet, budgetens längd och storlek, RPM-gränsen och de nya vikterna.
3. Fas 2, bättre klipp. Berättelsebetyget (hook, historia och payoff, där det svagaste styr), kraven på de första 2 sekunderna, förändringsbågen och viral-grunden per genre.
4. Fas 3, mer innehåll och konsekvens. Kanalpaket, uppvärmning, postningsplanen med ett klipp om dagen per kanal, ompostning till TikTok och Instagram, startsidan "Idag", massåtgärder i kön och guiden för nya kampanjer.
5. Fas 4, vinnar-läget och mätning. Fart efter 1 till 3 timmar, varianter av vinnare, data per klipp och lärorundan.
6. Fas 5, ögonblickslistan och sök. Lägena "Visa ögonblicken" och "Sök efter något", tabellen `moments`, förklarad poäng och parallella valanrop.
7. Fas 6, Editing-fliken och editorn version 1. Enligt `blueprint-editing-fliken.md`.
8. Fas 7, editorn version 2 och resten. Musik, nyckelbilder, bildrutor i urvalet, ansiktsföljande reframe (`face`) och live-läget.
9. Fas 8, kvalitetsläget. Receptboken: referensklipp analyseras och blir recept som momentfindern och klippen kan bygga på. Se avsnittet Receptboken nedan.

Målen i `docs/klipp/BYGGPLAN.md` gäller: minst 7 av 10 träffar mot facit och under 5 minuters arbete per postat klipp. Ett tredje mått läggs till: antal postade klipp per vecka och hur många av dem som når kampanjens minimum för betalning. Det är volymen gånger träffsäkerheten som ger pengar.

## Beslut från 5 december

- Gränsen i abonnemanget planeras inte. Tar den slut går appen över till API-nyckeln eller väntar.
- Ögonblicken visas först som lista (fas 5) och senare som tidslinje med chattgraf.
- Förhandsvisningen spelas ur original-VOD:en. Lågupplöst kopia bara om det går segt.
- Klipp från editorn går direkt till Ready to post när regelpanelen är grön.
- Läget gäller alla källor från start.
- Volym: 3 till 4 nya klipp om dagen per kampanj, ett per YouTube-kanal, som också postas på TikTok och Instagram.
- "Visa ögonblicken" kör Claudes fulla urval.

## Receptboken

Receptboken är första delen av kvalitetsläget (fas 8). Den lär appen av klipp som redan har gått bra.

Du ger appen 1 till 5 referensklipp, som länkar eller filer. Appen kör rea-video på varje klipp. Rea-video mäter klipprytm, text i bild, undertextstil, musik och energi. Talet tas från appens egen transkribering.

Claude gör om resultatet till ett recept: hook, typ av ögonblick, upplägg, spänning, payoff, längd, klipprytm, text i bild och musikens känsla. Flera klipp ger också ett gemensamt koncept.

Recepten sparas i tabellen `recipes`, kopplade till kreatör, kampanj och genre. En knapp söker ögonblick i kreatörens egna VOD:er som passar receptet. Varje klipp sparar vilket recept det byggdes på.

### Regler

- Referensvideorna används bara för analys. Ingen bild, inget ljud och ingen musik från dem hamnar i våra klipp.
- Nedladdade referensvideor raderas efter analysen. Bara receptet och några små miniatyrbilder sparas.
- Rea-video körs offline, utan bildmodell (VLM) och utan egen taligenkänning. Modellerna laddas ner en gång till SSD:n.

### Rea-video i appen

Rea-video är låst till en commit och installeras med extran `receptbok`. Licensen står i `THIRD_PARTY_NOTICES.md`.

```bash
pip install -e ".[receptbok]"
python -m rea_video decompose klipp.mp4 -o ut --lang en --no-vlm --ocr-lang en --no-asr --no-survey --no-moments
```

# Morgonrapport 2026-12-06

Läget kl 09. Repo-mastern skrev rapporten. Den sammanfattar natten mellan 5 och 6 december.

## Det du måste ta ställning till

Ny fas 1 har gränsen 65 för notiser om kampanjer. Bara 4 av 409 kampanjer har en Twitch-kanal. De andra får därför 5 av 20 poäng för kreatören. En exempelkampanj gick från 66 till 57. Gränsen är kvar på 65. Svara om den ska sänkas.

Musikbiblioteket i gamla fas 5 är tomt. Inga låtar och inga typsnitt laddades ner i natt. Lägg själv in fri musik med licens under fliken Musik.

När ett klipp börjar med hooken startar musiken efter hooken. Det är beslut B25 i gamla fas 5. Säg till om musiken ska starta från början i stället.

Ny fas 5 är inte till stor del klar. Kärnan finns, men fem delar saknas. Se listan längre ned. Svara om en planerare ska bygga det som saknas.

Ny fas 3 och ny fas 4 var inte klara kl 09. Ny fas 3 granskas och får en fixrunda. Ny fas 4 startar när ny fas 3 är mergad.

## Det som är mergat till dev

PR 48: fas 0, kostnad per körning och KLIPP_AI_ENGINE. https://github.com/robinhel/ai-clip-creator/pull/48

PR 49: gamla fas 3, Editing-fliken och editorn version 1. https://github.com/robinhel/ai-clip-creator/pull/49

PR 50: docs/plan i ny version, bara formen omskriven. https://github.com/robinhel/ai-clip-creator/pull/50

PR 51: gamla fas 1, ögonblickslistan. https://github.com/robinhel/ai-clip-creator/pull/51

PR 52: gamla fas 2, sökningen och viral-grunden. https://github.com/robinhel/ai-clip-creator/pull/52

PR 53: ny fas 1, kampanjbetyget. https://github.com/robinhel/ai-clip-creator/pull/53

PR 54: ny fas 2, bättre klipp med berättelsebetyget. https://github.com/robinhel/ai-clip-creator/pull/54

PR 55: gamla fas 5, editorn version 2, musik, face, bildrutor och live. https://github.com/robinhel/ai-clip-creator/pull/55

Inget är släppt till main. Appen i huvudmappen kör fortfarande main.

## Det som återstår

Ny fas 3: kanalpaket, uppvärmning, postningsplan, startsidan Idag, massåtgärder och guiden. Bygget är klart och granskas. Åtta fel ska rättas före PR.

Ny fas 4: vinnar-läget, fart, varianter, data och lärorunda. Inte startad.

Ny fas 5: det som saknas enligt listan nedan.

## Listan för ny fas 5 till 7

Listan bygger på koden i dev efter PR 55. Agenten letade med git grep i campaign, src/clipsmith och web. Inget är provat i appen för listan.

### Fas 5, ögonblickslistan och sök

Kärnan finns. Läget Visa ögonblicken finns i campaign/api.py och campaign/pipeline.py. Läget Sök finns i campaign/search.py. Tabellen moments finns i campaign/moments.py. Förklarad poäng finns i campaign/explain.py och web/components/MomentsList.tsx. Klipp dessa och Avfärda finns i campaign/moments_api.py.

Lägg till eget saknas. Bara typen finns i web/lib/types.ts.

Öppna i editorn från ett ögonblick saknas. POST /clips/{id}/editing i campaign/editor_api.py tar bara klipp.

Massåtgärder för valda ögonblick saknas i listan.

Parallella valanrop saknas. campaign/selector.py frågar en kandidat i taget.

Strömmande ögonblick saknas. Ögonblicken sparas först när hela urvalet är klart, och sidan frågar inte efter nya.

Statusen ogonblick_klara finns inte. Körningen blir done med en text i stället.

### Fas 6, editorn version 1

Fasen är till stor del klar. Editing-fliken, receptet, regelpanelen, tidslinjen, transkriptet, rubrikförslag, undertextstil, layout, textlager, mallar och ångra finns. Filerna finns i campaign/editor_api.py, campaign/recipe.py och web/components/editor.

Ögonblick som Editing-segment saknas. Det hänger ihop med Öppna i editorn i fas 5.

### Fas 7, editorn version 2

Fasen är till stor del klar. Musik och ducking, nyckelbilder, flera spår, animerad text, övergångar, B-roll, MCP för receptet, bildrutor per kampanj, face och live finns. Filerna finns i campaign/music_library.py, campaign/audio.py, campaign/recipe.py, campaign/mcp_server.py och campaign/live.py.

Tidslinjen över hela VOD:en finns bara delvis. campaign/timeline_api.py och web/components/SignalTimeline.tsx visar den på körningens sida. Den går bara att titta på, och ett klick öppnar inget.

### Gamla fas 4

Varje del av gamla fas 4 har en plats. Mallar ligger i fas 6 och finns. Massåtgärder ligger i fas 3 och fas 5. Delen i fas 5 saknas. Parallella valanrop och strömmande ögonblick ligger i fas 5 och saknas. Tidslinjen över hela VOD:en ligger i fas 7 och finns delvis. Ögonblick som Editing-segment ligger i fas 6 och saknas.

## Beslut som mastern tog i natt

Ny fas 1 byggdes direkt, eftersom den inte beror på de gamla faserna.

Ny fas 2 väntade på gamla fas 2, eftersom viral-grunden byggdes där.

Granskarna var nya agenter utan byggarnas historik.

Grenarna för de nya faserna döptes om till ny-fas-N.

Behörighetskontrollen nekade push i flera fas-sessioner. Mastern pushade då enligt nattuppdraget och öppnade PR med auto-merge. Ingen force-push gjordes.

Varje video spelades in på egna portar. Portarna 8000 och 3000 för appen rördes inte.

Provet av den riktiga kedjan i ny fas 1 gjordes bara på korta Twitch-klipp med abonnemanget. Ingen VOD laddades ner och inget kostade pengar.

Raden Budget lasts i ny fas 1 visade Unknown fast värdet fanns. Mastern lät rätta den före PR.

## Beslut som planerarna tog

Gamla fas 2: sökningen tolkar och rankar med Haiku, med gratis textsök emellan. Grunden får regler först vid 50 mätta klipp. KLIPP_GRUND=0 stänger av den.

Gamla fas 5: live-bevakningen får valet Make clips eller Show moments. Ducking sänker musiken 18 dB. Musiken är av som förval.

Ny fas 1: vikterna i kampanjbetyget följer planen. Kampanjer med mindre än 3 dagars budget sorteras bort, utom arrangörer du redan kör. Din egen rättelse av kreatörens poäng vinner.

Ny fas 2: berättelsebetyget är det lägsta av hook, story och payoff. Den nya poängen gäller bara när alla fyra nya delbetyg finns, så gamla klipp behåller sin poäng. En svag start utan cold open ger 10 poäng mindre. En tyst början tas bort, men inte om klippet blir för kort.

Ny fas 3: postningsplanen är ett förslag. Inget postas förrän du trycker Schedule today's plan. Tiderna är fasta, utan slump.

Alla beslut står i planfilerna i valvet, under Klippverktyget.

## Det som hoppades över och varför

Apify som tredje källa för visningar i ny fas 1. Nattuppdraget förbjöd Apify-körningar.

Omdömen från Whop i ny fas 1. Källan saknar fältet.

Gula råd från grunden i editorn i gamla fas 2. De kom i stället med i ny fas 2.

Att flytta rubrik, kampanjtext och overlay i gamla fas 5. Det kräver en ny ritning av hooken.

Nya typsnitt och låtar i gamla fas 5. Nedladdning kräver ditt ja.

Serier, som dag 1 mot dag 30, i ny fas 2. De hör till fas 4.

Bildbyten i öppningsbetyget i ny fas 2. Bildrutor hör till fas 7.

Automatisk uppvärmning och automatisk inskickning på Whop i ny fas 3. Båda är förbjudna.

## Fel och risker

CI blev röd två gånger i natt, en gång per sak. Båda rättades i första försöket.

PR 52: testerna för viral-grunden föll, eftersom genre alltid skickades till add_link. Lokalt doldes felet av 13 kända ImportError för clock.

PR 55: ett test väntade sig syftet valja, men anrop med bildrutor loggas som valja+bilder enligt planen. Bara testet ändrades.

Kvar på dev: tests_campaign/test_fas2_grund.py ger ImportError när filen körs ensam, på grund av en cirkulär import mellan profiles_api, taste_api, api och general_api.

Kvar på dev: syftet valja+bilder saknar etikett i web/lib/overviewData.ts och visas med sitt råa namn.

Kvar på dev: i ny fas 1 flyttar sig kortet i listan när betyget ändras efter en rättelse.

## Prova för hand

Gamla fas 2: kör Search for something med frågan rage på en riktig VOD och klipp en träff.

Gamla fas 2: välj genren GTA och se att samlingen hämtar och mäter klipp under en vecka.

Gamla fas 5: lägg in en fri låt med licens och prova musiken i editorn.

Gamla fas 5: slå på fyra bildrutor för en kampanj och jämför kostnaden per körning.

Gamla fas 5: prova face på en riktig VOD.

Gamla fas 5: be Claude via MCP ändra ett recept, till exempel gul undertext.

Ny fas 1: se att scouten bedömer en kreatör med abonnemanget och att poängen syns i listan.

Ny fas 2: kör en VOD och se Story, Arc och Opening i klipplistan.

Ny fas 2: öppna ett klipp i editorn och se de gula råden.

Ny fas 2: se att ett klipp med tyst början blir kortare i början.

Ny fas 2: jämför träffarna mot facit med och utan ny fas 2.

## Videor

Gamla fas 2: /Volumes/SSD/klipp.noindex/videor/fas2/sokningen.mp4

Gamla fas 5: fas5-editorn.mp4 i valvet under Klippverktyget.

Ny fas 1: ny-fas1-scouten.mp4 i valvet under Klippverktyget.

Ny fas 2: /Volumes/SSD/klipp.noindex/videor/ny-fas-2/ny-fas-2-demo.mp4

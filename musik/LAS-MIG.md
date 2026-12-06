# Musik

Här ligger musik och bakgrundsljud till egna videor. Varje kampanj har en egen mapp, till exempel `musik/skiimasktimmy/`.

Lägg till musik med knappen Lägg till musik på Egna videor. Den sparar filen i kampanjens mapp. Finns namnet redan får den nya filen ett tillägg, så att inget skrivs över.

## Filer som går

- Ljudfiler: .mp3 .m4a .aac .wav .ogg .flac
- Videor: .mp4 .mov .m4v .webm .mkv. Då används videons ljud.

En fil utan ljud nekas.

## Så används musiken

Välj Musik under ljudet på Egna videor. Musiken spelas i normal hastighet från vald start. Den tonar in i början och ut mot klippets slut. Reglaget för originalljudet går från 0 till 100 procent.

Läs kampanjens regel vid valet. Vissa kampanjer vill att streamens ljud hörs tydligt.

## Licens, stämning och BPM

Licens, stämning och BPM sparas i `musik/index.json`. Nyckeln är `<kampanj>/<fil>`.

Skriv licensen när du lägger till musik. En fil som redan ligger i mappen får licens med knappen Add license i editorn.

Editorn använder bara låtar med sparad licens. En låt utan licens ger rött i regelpanelen.

## Regler

- Lägg bara musik som du har rätt att använda.
- Musikfilerna checkas inte in i git. Bara den här filen gör det.

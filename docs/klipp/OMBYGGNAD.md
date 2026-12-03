# Ombyggnad av clipsmith

Listan är klar. Alla 14 punkter är gjorda eller strukna. Listan uppdaterades 2026-12-03.

Listan skrevs 11 november 2026. Då beskrev den vad som skulle byggas om i clipsmith.
Nu säger den vad som blev gjort, var det finns och hur.
Där bygget blev annorlunda än planen står det under varje punkt.

## Före listan

Filen `src/clipsmith/llm/prompts.py` är utbytt mot en engelsk version för korta klipp.
Originalet var skrivet för en spansk streamer och klipp på 150 sekunder.

## Fas 1

### 1. Testet som väntade sig spanska

Gjord. Testet `test_build_stream_context_contains_channel` i `tests/unit/selection/test_selector.py` kollar nu ordet "English".

### 2. Claudes val går via budgetspärren

Gjord. Metoden `pick` i `src/clipsmith/llm/anthropic_provider.py` anropar `Budget.check()` före anropet.
Efter anropet loggar den med `Budget.record`.
`BudgetExceeded` fångas inte, så körningen stannar när budgeten är slut.

### 3. Den incheckade inloggningsuppgiften

Gjord. Delen `cloud:` finns inte längre i `config.yaml`.

### 4. Inga tvingade klipp

Gjord. `min_picks` är en inställning i `ClipConfig` i `src/clipsmith/config/models.py`.
Standardvärdet är 0.
Funktionen `select_clips` i `src/clipsmith/selection/selector.py` tvingar då aldrig igenom ett klipp som Claude sa nej till.

## Fas 2

### 5. Format och höjdpunkt i valet

Gjord. `ClipPick` i `src/clipsmith/llm/base.py` har fälten `format`, `payoff_start_s` och `payoff_end_s`.
Fältet heter nu `title`.
Det gamla namnet `title_es` går fortfarande att läsa.
Prompten i `src/clipsmith/llm/prompts.py` tar emot kampanjens format.

### 6. En kodning mindre och valbar kodare

Gjord, men på ett annat sätt än listan sa.
Overlay och text bakas inte in i clipsmiths rendering.
Det blev inte ett enda pass, av två skäl.

Det första skälet är redigeraren, versionerna och varianterna.
De gör om finish från ett rent råklipp.
Är texten inbakad i råklippet går den inte att byta.

Det andra skälet är VOD-filen.
Ett pass direkt ur VOD:en kräver att VOD-filen finns.
Robin kan ta bort VOD-filen i appen.

I stället kodas råklippet nästan förlustfritt.
Då tappar slutklippet kvalitet en gång, i finish, och inte två gånger.
Kodarraderna för råklippet finns i `MELLANFIL_ARGS` i `campaign/finish.py`.
Funktionen `mellanfil_args` väljer rad efter `KLIPP_ENCODER`.

Kodaren är valbar med `KLIPP_ENCODER`.
Värdena är `libx264`, `h264_nvenc` och `h264_videotoolbox`.
Förvalet är `libx264`.
clipsmith tar emot kodarraderna via `reframe.video_args` i `src/clipsmith/rendering/clipper.py`.
Utan `video_args` kodar clipsmith som förut, med libx264 crf 23.

Ett prov jämförde kodarna mot en förlustfri kodning.
`h264_videotoolbox` med `-b:v 20M` gav bäst bild, SSIM 0,9932.
Den tog 17 sekunder.
libx264 tog mellan 105 och 374 sekunder.
SSIM är ett mått på hur lik bilden är originalet, där 1 är helt lik.

### 7. Undertexter i säker zon

Gjord. Placeringen finns i `src/clipsmith/rendering/captions.py`.
I staplat läge ligger undertexten i skarven mellan facecam och gameplay.
Annars ligger den ovanför `safe_zone.bottom`.
Om zonen är mätt mot en skärmbild från TikTok är okänt.

### 8. MCP-server

Gjord, men med andra verktyg än listan sa.
Servern finns i `campaign/mcp_server.py`.
Verktygen anropar appens API på port 8000.
Exempel är `summary`, `list_clips`, `update_clip`, `edit_clip`, `start_run` och `finish_run`.
Verktygen `queue`, `decide`, `candidates` och `cut` från listan finns inte under de namnen.

## Fas 3

### 9. Höjdpunkten först

Gjord, men i finish och inte i `clipper.py`.
Funktionen `hook_span` i `campaign/timemap.py` tar fram höjdpunkten ur `payoff_start_s` och `payoff_end_s`.
Höjdpunkten är högst 3 sekunder.
Finish lägger den först i klippet när profilen har `cold_open` på.
Funktionen `plan` i samma fil gör tidskartan, och `move_words` flyttar undertexternas tider.

### 10. Chatten reagerar efter ögonblicket

Gjord. Inställningen `chat_lag_s` finns i `CandidatesConfig` i `src/clipsmith/config/models.py`.
Funktionen `compute_density_scores` i `src/clipsmith/candidates/math.py` drar värdet från chattoppens tid.
Standardvärdet är 0.

En mätning jämförde värdena mot facit.
Den tog topp 20 kandidater mot 45 ögonblick i facit, på två VOD:er.
Värdet 0 gav 17 träffar, 5 gav 15, 8 gav 14 och 12 gav 17.
Ett annat värde gav ingen vinst, så värdet stannar på 0.

### 11. Claude läser hela transkriptet

Gjord, men i Robins lager och inte i clipsmith.
Läget finns i `select_full` i `campaign/hela_transkriptet.py`.
Det slås på med `KLIPP_SELECTION=full`.
Förvalet är `KLIPP_SELECTION=candidates`, alltså dagens läge.

En mätning jämförde de två lägena mot facit.
Med topp 10 gav dagens läge 8 träffar.
Hela transkriptet gav 3 träffar.
Dagens läge stannar därför som förval.
Mätningen kostade 0,83 USD.

### 12. Facecam-rutan

Gjord. Rutan är inskriven för hand i `config.timmy.yaml`, under `reframe.webcam_rect`.
Det finns också `webcam_rects` med två rutor.

## Fas 4

### 13. Nattlig bevakning

Struken.
Live-läget i `campaign/live.py` klipper redan medan streamen pågår.
Varje körning går via `run_campaign_vod` i `campaign/pipeline.py`, och den kör finish.
Klippen hamnar då i godkänn-kön utan `clipsmith watch`.
`clipsmith watch` kör bara clipsmiths egen pipeline, utan finish och klipplogg.

### 14. Lär av resultaten

Gjord, som lärandet etapp 1 till 4.
Koden finns i `campaign/larande.py`, med funktionen `run_round`.
Lärandet läser klippen och deras visningar.
Det föreslår ändringar i kampanjprofilen, till exempel längd, format och hashtaggar.
`run_campaign_vod` i `campaign/pipeline.py` startar en lärorunda i bakgrunden efter en körning.

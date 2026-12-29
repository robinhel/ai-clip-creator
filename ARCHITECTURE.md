# Klippappens arkitektur

Filen beskriver koden på origin/main, commit 32d1458, den 5 december 2026.

Allt här bygger på kod, config och docs i repot. Varje påstående anger fil eller modul. Det som inte går att se i repot står som okänt.

En trolig bugg betyder här att någon har sett felet i koden. Ingen har provat det i en körning.

## 1. Syfte och vad verktyget gör i dag

Klippappen är en fork av clipsmith. Den gör kampanjklara klipp i formatet 9:16 av Twitch-streams. Klippen är till för Whop Content Rewards.

En VOD är en sparad Twitch-stream som går att titta på i efterhand. Appen hämtar VOD:en, hittar bra ögonblick, klipper dem stående och lägger på text. Sedan granskar en människa klippen innan de postas.

Målet står i `docs/klipp/BYGGPLAN.md`. Klippen ska nå 2 000 visningar med några minuters eget arbete per klipp. Måtten är andel klipp över 2 000 visningar och engagemang minst 0,9 procent. Till det kommer minst 7 av 10 träffar mot facit och under 5 minuter arbete per postat klipp.

Repot har tre delar. `src/clipsmith/` är originalet. `campaign/` är kampanjlagret som forken lagt till. `web/` är webbappen i Next.js.

Kampanjlagret är stort. `campaign/` har 93 Python-filer och cirka 29 750 rader. Webben har cirka 27 000 rader utan testfiler i `web/lib`, `web/app` och `web/components`.

Appen kan i dag hämta en Twitch-VOD, en länk eller en egen fil. Den transkriberar, väljer ögonblick med Claude, klipper till 9:16 och lägger på overlay, rubrik och undertext. Den kontrollerar klippen mot kampanjens regler och visar dem i en godkänn-kö. Den laddar upp till TikTok, YouTube och Instagram och hämtar visningar.

## 2. Hela flödet steg för steg

### Två körvägar

Det finns två vägar genom koden. De ger olika resultat, så det är viktigt att hålla isär dem.

Väg A är originalets väg från kommandoraden. `clipsmith run-vod` i `src/clipsmith/cli/run.py` och `POST /runs` i `src/clipsmith/api/routes/runs.py` kör `process_vod` i `src/clipsmith/pipeline.py`. Den gör alla steg från hämtning till färdiga råklipp. Sedan gör `python -m campaign finish` klippen kampanjklara via `finish_vod` i `campaign/workflow.py`.

Väg B är appens väg. Webben anropar `POST /campaign/runs` i `campaign/api.py`. Den startar `run_campaign_vod` och `make_clips` i `campaign/pipeline.py`. Väg B har egen hämtning, egen transkribering, eget val och egen klippning.

Appen använder väg B. Webben anropar bara `GET /runs/{id}` från clipsmiths eget API, enligt `web/lib/api.ts`. Allt annat går till `/campaign/...`.

I väg B anropar `make_clips` clipsmiths `process_vod` med `skip_download`, `skip_transcribe` och `skip_select`. Då gör clipsmith bara webbkamera, chatt och kandidater. Det står i `campaign/pipeline.py`.

En följd är att förbättringar i clipsmiths egen hämtning, transkribering och val inte påverkar appens körningar. Repliker, minne, smak och exempel finns bara i väg B.

Samma `run_campaign_vod` används också av `python -m campaign local` i `campaign/cli.py` och av live-läget i `campaign/live.py`.

### Start av en körning

`_create_run` i `campaign/api.py` kontrollerar flera saker före start. Kampanjen måste vara klar och längden inom profilens gränser. SSD:n måste vara ansluten och budgeten får inte vara slut. VOD:en får inte vara live, och kanalen måste vara kampanjens kanal.

Läget General, profilen `_ingen`, får ta länkar och andra kanaler. Det får också en kampanj med `source.links: true`.

Bara en körning åt gången går. Låset heter `_start_lock`, och `app.state.active_run_id` håller körningens id. En andra körning får svaret 429. Svaret 409 kommer när redigeraren håller låset. clipsmiths `POST /runs` svarar också 429.

Körningen går som FastAPI BackgroundTasks. Den kör alltså i samma process som servern. En omstart av API:t dödar körningen. Vid nästa start markerar `_fail_interrupted_runs` i `src/clipsmith/api/app.py` den som misslyckad.

En körning kan avbrytas. `cancel(run_id)` i `campaign/pipeline.py` sätter en flagga. Flaggan läses före varje steg, varje Claude-anrop och varje klipp.

### Kampanjprofil

Varje kampanj har en YAML-fil i `profiles/`. `load_profile` i `campaign/profile.py` läser den till dataklassen `Profile`.

Profilen styr bland annat streamer, språk, klipplängd, format, overlay, krav på facecam, säker zon, caption, ljudnivå, konton och postningsregler. Den pekar också ut vilken clipsmith-config som gäller med fältet `clipsmith_config`.

Några fält visas bara som text i appen, till exempel `source.allowed`, `source.banned`, `approval` och `other_rules`. Det står i `campaign/profiles_api.py`.

Appen ändrar profiler via `campaign/profiles_api.py` och `campaign/profile_edit.py`. Varje ändring loggas i tabellen `profile_changes` och kan ångras, enligt `campaign/profile_changes.py`.

### Steg 1: tittarnas Twitch-klipp

Före hämtningen hämtar `_existing_clips` i `src/clipsmith/pipeline.py` kanalens egna Twitch-klipp. Det sker via Twitch Helix API i `src/clipsmith/twitch/client.py`. Listan sparas i `work/<vod>/twitch_clips.json`.

Steget kräver `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` och kanalens användar-id. Väg B hämtar id:t med `_twitch_ids` i `campaign/pipeline.py`. Via `POST /runs` är id:t alltid tomt enligt `src/clipsmith/api/worker.py`, så där används signalen aldrig.

### Steg 2: nedladdning

I väg B hämtar `download_vod` i `campaign/download.py` en Twitch-VOD. Den kör twitch-dl med `--no-join`, och sedan slår ffmpeg ihop delarna med `join_segments`. Docstringen säger varför: twitch-dl:s egen hopslagning fastnar på VOD:er som var live vid hämtningen.

En länk hämtas av `download_link` i `campaign/link.py` med yt-dlp. Det fungerar för till exempel YouTube och Kick. Funktionen kontrollerar att adressen är offentlig och har en spärr för filstorlek. Kör-id:t blir `link_` och en del av en sha1-summa.

En egen fil hämtas inte alls. Den ligger redan i `work/<id>/<id>.mp4`.

`download_part` i `campaign/download.py` hämtar en del av en VOD med `--start` och `--end`. Live-läget kör körningar på en del av en VOD.

I väg A hämtar `download_vod` i `src/clipsmith/twitch/downloader.py` VOD:en med twitch-dl som underprocess.

### Steg 3: webbkamera

`load_or_detect_webcam_rect` i `src/clipsmith/rendering/detect.py` hittar webbkamerans ruta. Den tar 20 bildrutor med ffmpeg och letar ansikten med OpenCV. Resultatet sparas i `work/<vod>/webcam_rect.json`.

En ruta i config går före. När config har flera rutor väljer `choose_webcam_rect` den bästa per klipp med 5 bildrutor.

Steget kräver extran `vision`. Utan den hoppas steget över med en varning.

### Steg 4: transkribering

Transkribering betyder att talet i videon blir text med tider för varje ord.

I väg B finns två motorer. Den ena är Berget i molnet, `transcribe_vod` i `campaign/transcribe.py`. Den skickar ljudet i bitar om 30 minuter till Bergets API. Modellen är `Systran/faster-whisper-large-v3` enligt `campaign/config.py`.

Den andra är lokal faster-whisper, `transcribe_local` i `campaign/local_whisper.py`. Den använder clipsmiths `transcribe` med modellen i `LOCAL_WHISPER_MODEL`, förval `small`.

`TRANSCRIBE_ENGINE` väljer motor. Utan värde blir det Berget om `BERGET_API_KEY` finns, annars lokalt. Det står i `campaign/config.py`.

I väg A kör `transcribe` i `src/clipsmith/transcription/transcriber.py` faster-whisper. Den använder GPU bara via CUDA, annars CPU. Det finns ingen väg för Apples GPU i `_detect_device`.

Båda vägarna sparar `work/<vod>/transcript.json`. Finns filen läses den i stället för en ny transkribering.

### Steg 5: chatt

`download_chat` i `src/clipsmith/twitch/chat.py` hämtar chatten från Twitch GQL. Den använder ett fast persisted-query-hash och ett publikt webb-Client-ID. Kommentaren säger att det fungerade i maj 2026.

Varje meddelande får en markering för `!clip` och ett antal hype-emotes. Chatten sparas i `work/<vod>/chat.json`.

Vid en länk eller egen fil skriver `campaign/link.py` en tom `chat.json`.

### Steg 6: kandidater

En kandidat är en tidpunkt i VOD:en som kan bli ett klipp. `build_candidates` i `src/clipsmith/candidates/builder.py` tar fram kandidaterna.

Koden har sex signaler. CLAUDE.md säger fem, men koden har också bildbyten.

Signal ett är tittarnas Twitch-klipp. Poängen växer med antalet visningar och har ett tak, `existing_clip_boost`.

Signal två är `!clip` i chatten, med poängen `clip_command_boost`.

Signal tre är chattens täthet. `compute_density_scores` i `src/clipsmith/candidates/math.py` letar toppar i ett glidande fönster. Forken har lagt till reaktionsord, tak per avsändare, ökning mot förra fönstret och chattfördröjning.

Signal fyra är hype-ord i transkriptet.

Signal fem är ljudets styrka. `src/clipsmith/candidates/audio.py` mäter ljudnivån med ffmpeg och sparar den i `work/<vod>/audio_rms_v2.json`.

Signal sex är bildbyten. `src/clipsmith/candidates/scenes.py` kör bara när `scene_enabled` är på, som i `config.blizzard_nordics.yaml`.

Händelser nära varandra slås ihop till en kandidat av `_dedupe`. Sedan skalas poängen till 1 till 100. Kandidaterna sparas i `work/<vod>/candidates.json`.

### Steg 7: repliker

Repliker finns bara i väg B. `add_lines` i `campaign/repliker.py` låter Claude Haiku läsa transkriptet i bitar om 40 000 tecken. Haiku letar roliga repliker.

Högst 5 repliker blir extra kandidater, enligt `SLOTS`. De sparas i `work/<vod>/repliker.json`. Steget körs bara när väljaren är Anthropic och `KLIPP_REPLIKER` inte är 0.

### Steg 8: AI-urval av ögonblick

Väg B bygger först en kontext. `_with_memory` i `campaign/pipeline.py` lägger körningens fokus, minnet, smaken och smakfilen i fältet `focus`. Sist läggs exempelklipp till med `examples_block` i `campaign/prompts.py`. Avsnitt 3 beskriver delarna.

Förvalet är val per kandidat. clipsmiths `select_clips` i `src/clipsmith/selection/selector.py` skickar ett anrop per kandidat, ett i taget. Varje anrop får transkriptet runt kandidaten.

Claude svarar med start- och slutcitat. Koden räknar fram tiderna från orden med `_times_from_quotes`. Går det inte snäpps tiderna till meningsgränser.

Efter valet gör `_calibrate` ett extra anrop. Det ger alla valda klipp en slutpoäng från 0 till 100 sida vid sida.

Med `KLIPP_SELECTION=full` gör `select_full` i `campaign/hela_transkriptet.py` ett enda anrop med hela transkriptet. Vid ett trasigt svar faller den tillbaka till val per kandidat. Förvalet är `candidates`, enligt `campaign/config.py`.

Med `select: signals` i clipsmith-configen väljer koden de bästa kandidaterna utan Claude. Det kallas snabbläget.

Under valet ändrar `campaign/pipeline.py` värdet `selector.WINDOW_PRE_S` för hela processen och sätter tillbaka det efteråt.

Svaret sparas i `picks.json`. Det innehåller tider, titel, rubrik, format, poäng och fyra delbetyg.

### Steg 9: klippning till 9:16

`cut_picks` i `campaign/pipeline.py` anropar clipsmiths `cut_all_clips` i `src/clipsmith/rendering/clipper.py`. Den kör ett ffmpeg-anrop per klipp, ett i taget.

Layouten heter reframe-läge. `_video_filter` och `_stacked_filter_complex` i `clipper.py` har lägena `none`, `center`, `webcam`, `stacked`, `fit`, `zoom`, `square` och `split`. `stacked` lägger webbkameran överst och spelet under. `zoom` lägger bilden på svart bakgrund. `split` lägger klippet i övre halvan. `campaign/finish.py` lägger en tyst bakgrundsvideo i den undre halvan och rubriken i en vit ruta mitt emellan.

Läget `face` finns i `src/clipsmith/config/models.py` men är inte byggt. Koden faller då tillbaka till mittbeskärning.

I väg B kodas råklippet nästan förlustfritt med `mellanfil_args`. Undertexten bränns inte in här. I stället sparas orden per klipp i `clip_NN.words.json`, så att orden går att rätta i redigeraren.

Råklippen hamnar i `out/<vod>/run_<id>/`. I väg A hamnar de i `out/<vod>/` och har undertexten inbränd av `src/clipsmith/rendering/captions.py`.

### Steg 10: overlay, rubrik och undertext

Steget heter finish. `finish_vod` i `campaign/workflow.py` anropar `finish_clip` i `campaign/finish.py` för varje klipp. Båda vägarna går hit.

`finish_clip` gör ett eget ffmpeg-pass. Det lägger på overlay-bilden från `overlays/`, kampanjens fasta text, rubriken överst och den inbrända undertexten. Det jämnar också ut ljudnivån.

Kodaren väljs med `KLIPP_ENCODER`. Förval är `libx264`. Det går också att välja `h264_nvenc` eller `h264_videotoolbox`.

`campaign/timemap.py` kan ta bort tystnad och utfyllnadsord. Med `cold_open` läggs höjdpunkten först i högst 3 sekunder.

Rubriken kommer från Claudes fält `headline` i `picks.json`. `headline_problems` i `campaign/rubrik.py` kontrollerar den. Den ska ha 3 till 7 ord, högst 40 tecken och högst 2 emoji. Den får inte ha svordomar eller bete som "wait for it".

En rubrik med fel används inte. Då används titeln i stället, via `headline_text` i `campaign/caption.py`.

Reglerna för rubriken står två gånger. De står som text i `HEADLINE_RULES` i `src/clipsmith/llm/prompts.py` och som konstanter i `campaign/rubrik.py`. De hålls lika för hand.

### Steg 11: caption

Caption är texten under inlägget. `build_caption` i `campaign/caption.py` bygger den ur profilens mall, obligatoriska ord, hashtags, spelets hashtag och en taggrad. Inget AI används.

Captionen sparas också som en textfil i `klara/` bredvid det färdiga klippet.

### Steg 12: bildgranskning

`review_clip` i `campaign/review.py` tar 4 bildrutor ur klippet. Claude Haiku svarar om facecam, text och overlay syns och om text täcker ansiktet.

Granskningen körs inte i snabbläget, inte i General och inte med `--no-review`. Ett fel eller slut budget blir en varning, inte ett stopp. Det står i `campaign/workflow.py`.

### Steg 13: regelkontroll

`check_source` i `campaign/rules.py` kräver att råklippet är 1080 gånger 1920 pixlar.

`check_clip` i `campaign/rules.py` ger problem och varningar. Ett problem stoppar klippet. Kontrollen tittar på längd, ljud, kampanjens text och overlay, caption, format och svaret från bildgranskningen.

`check_caption` i `campaign/caption.py` letar platshållare, svordomar, förbjudna ord, fel taggrad, för många hashtags och saknade obligatoriska ord.

Ett klipp med problem får status `underkand`. Annars blir status `renderad`.

### Steg 14: granskningskö

Klipploggen i `campaign/cliplog.py` har statusarna `renderad`, `underkand`, `godkand`, `nekad`, `postad`, `postad_utan_lank`, `inskickad`, `analytics_inskickad` och `betald`.

I webben går kön under `/queue` med flikarna To review, Ready to post, Submit och Posted. Ett ja eller nej skickas med `PATCH /campaign/clips/{id}` till `_patch_clip` i `campaign/api.py`.

Ett ja kräver att klippet saknar problem och har ett format om kampanjen har format. `approval_problems` i `campaign/rules.py` kontrollerar captionen igen. En ändrad caption kräver ett nytt ja. Ett nej kan ha en orsak från `REJECT_REASONS`.

På kommandoraden gör `python -m campaign approve` samma sak.

Redigeraren i `campaign/editor.py` kan trimma klippet och byta rubrik. Ett lås hindrar uppladdning och körning medan ett klipp redigeras.

### Steg 15: postning

TikTok sköts av `campaign/tiktok.py` och `campaign/tiktok_api.py`. Ett läge lägger klippet som utkast i TikTok-inkorgen. Där klistrar Robin in captionen själv. Direktpostning går bara som `SELF_ONLY` på ett privat konto tills TikTok har granskat appen, enligt docstringen.

YouTube Shorts sköts av `campaign/youtube.py` och `campaign/youtube_api.py` med YouTube Data API.

Instagram Reels sköts av `campaign/instagram.py` och `campaign/instagram_api.py` med Instagram Graph API. Docstringen listar flera saker som inte är bekräftade mot Meta. Schemaläggning, text per konto och förnyelse av token före 60 dagar är kvar att bygga.

Schemaläggning finns i `campaign/schedule.py`. En tråd laddar upp till YouTube och TikTok när tiden har kommit. TikTok utan direktpostning blir en påminnelse. Instagram postas bara med knappen.

Före uppladdning kontrollerar `clip_file` i `campaign/schedule.py` status, sparade problem och att klippet inte redan har ett inlägg där. `check_account` och `check_variant` kontrollerar antal inlägg per dag, avstånd mellan inlägg och att texten skiljer sig mellan konton.

Manuell postning loggas med `python -m campaign posted <id> <länk>` eller med en PATCH med länken.

Inskick till Content Rewards görs för hand. `campaign/preferences.py` har en hjälp som påminner om inskicket 30 minuter efter postningen.

Versioner och varianter i `campaign/versions.py` och `campaign/variant.py` gör ett nytt klipp ur ett godkänt klipp, till exempel för ett annat konto.

### Steg 16: statistik

En gång per dygn hämtar `fetch` i `campaign/visningar.py` visningar. TikTok läses med yt-dlp och vid behov med Apify. YouTube läses med Data API. yt-dlp tar över när ingen kanal är kopplad eller API:t inte svarar. Instagram hoppas över. Inlägg äldre än 30 dagar läses inte.

Robin kan också skriva in mått för hand med `python -m campaign stats` eller `PATCH /campaign/posts/{id}`.

Varje antal visningar sparas med tid i tabellen `post_views`. Då kan `campaign/metrics.py` se om ett inlägg nådde gränsen inom 7 dagar.

`campaign/facit.py` jämför valen med ett facit. Ett ögonblick räknas som träffat om det ligger i ett klipp, med 10 sekunders marginal.

### Andra vägar som gör klipp

Kampanjchatten i `campaign/chat.py` söker i transkriptet efter det Robin ber om och gör klipp av träffarna.

Efterlikna i `campaign/efterlikna.py` gör en egen version av ett viralt ögonblick ur streamerns VOD. `campaign/aterskapa.py` gör det en gång per dygn för toppklipp med minst 10 000 visningar. Klippen hamnar i To review, och inget postas.

Formatmallar i `format/*.yaml` och `campaign/formatjobb.py` gör klipp i ett viralt format.

Egna videor laddas upp via `campaign/uploads_api.py` och blir klipp att granska.

Live-läget i `campaign/live.py` läser chatten under streamen. En topp i chatten eller ett `!clip` blir en körning på en del av VOD:en, 90 sekunder före till 30 sekunder efter toppen.

### Bakgrundstrådar

Lifespan i `src/clipsmith/api/app.py` startar tre trådar när API:t startar.

`campaign/scout.py` letar nya clipping-kampanjer var tionde minut via ClippingAlphas MCP. Den ger dem betyg och skickar en notis på Macen.

`campaign/schedule.py` går var 30:e sekund. Den gör schemalagda uppladdningar och följer Instagram. En gång per dygn startar den hämtning av visningar och återskapa.

`campaign/live.py` bevakar streams som är live.

### Webben och MCP-servern

Webben i `web/` är Next.js 16 och React 19. Sidorna ligger i `web/app/`. Menyn finns i `web/components/SiteNav.tsx`.

Proxyn i `web/app/api/[...path]/route.ts` skickar alla anrop till API:t. Den lägger till API-nyckeln från `API_KEY` på servern, så nyckeln når aldrig webbläsaren. Den nekar andra Host-namn än localhost.

Körningssidan `web/app/runs/[id]/page.tsx` frågar efter läget var tredje sekund. Webben använder inte SSE. SSE är en ström där servern skickar händelser till webbläsaren.

MCP-servern i `campaign/mcp_server.py` låter Claude Code styra appen. MCP är ett protokoll för verktyg som en AI kan anropa. Servern har 44 verktyg och anropar appens API på port 8000.

## 3. Hur Claude och AI används

### Vägen till Claude

Kampanjlagret anropar Claude via `Brain.ask` i `campaign/brain.py`. Den kontrollerar budgeten före anropet och loggar kostnaden efter. Svaret tvingas i standardläget till JSON genom ett verktyg som heter `svar`.

Två anrop kör med `force_tool=False`: `campaign/hela_transkriptet.py` och chattsökningen i `campaign/chat.py`. Där väljer modellen verktyget själv. Svarar den med text läser Brain det första JSON-objektet i texten. Docstringen säger att Sonnet 5.5 inte tar ett tvingat verktyg.

Brain har ingen prompt caching. Prompt caching betyder att Anthropic sparar en del av prompten, så att nästa anrop blir billigare.

Brain har inga egna omförsök. Den skapar klienten utan `max_retries`, så Anthropic-SDK:ns standard gäller. I den installerade SDK:n 2.15.0 är standarden 2 omförsök vid nätverksfel, 429 och 5xx.

clipsmiths val går via `AnthropicProvider` i `src/clipsmith/llm/anthropic_provider.py`. Den har prompt caching på systemprompten och kontextblocket. Den stänger av SDK:ns omförsök med `max_retries=0`. I stället försöker den igen efter 5, 15 och 30 sekunder vid överbelastning och nätverksfel. Den loggar också kostnaden i kampanjlagrets budget.

### Modeller

`claude-sonnet-5-5` väljer klipp. Den står som `model_anthropic` i `config.timmy.yaml`, `config.blizzard_nordics.yaml` och `config.live.yaml`. Den används också för kalibrering, hela transkriptet och chattsökningen.

`claude-haiku-5-5` är förval för `review_model` i `campaign/config.py`. Den används för bildgranskning, smak, chatten och varianter. Den är hårdkodad i `campaign/repliker.py`, `campaign/viral_analys.py` och `campaign/viralpoang.py`.

`claude-sonnet-4-6` står i originalets `config.yaml` och är förval i `AnthropicProvider`.

`claude-opus-5-5` finns bara i `priser.yaml`. Ingen kod använder den.

Väg A kan också använda OpenAI eller Ollama, enligt `get_provider` i `src/clipsmith/llm/__init__.py`. De stöder inte svarsformatet `v2`, egna instruktioner eller bildrutor.

### Prompterna

Valets huvudprompt ligger i `src/clipsmith/llm/prompts.py`. Den har ett intro om Twitch-gaming, `SCORED_SYSTEM_PROMPT`, `HEADLINE_RULES` och `RANK_PROMPT` för kalibreringen.

Svaret har fyra delbetyg från 0 till 25: hook, engagement, value och shareability.

En kampanj kan byta introt med `llm.instructions` i sin config. `config.blizzard_nordics.yaml` gör det.

Kampanjlagrets prompter står som konstanter i varje modul. Exempel är `SYSTEM` i `campaign/review.py`, `campaign/repliker.py` och `campaign/taste.py`. Chattens prompter heter `INTERPRET` och `SEARCH` i `campaign/chat.py`.

`campaign/hela_transkriptet.py` bygger sin prompt med `str.replace` på texten i clipsmiths `prompts.py`.

Alla prompter är på engelska utom `INTERPRET`, som är på svenska.

### Anropen i en vanlig körning

Repliker gör ett Haiku-anrop per bit om 40 000 tecken.

Valet gör ett Sonnet-anrop per kandidat. Antalet styrs av profilens `max_candidates`, förval 20. Varje svar får högst 4 096 tokens.

Kalibreringen gör ett Sonnet-anrop per körning.

Bildgranskningen gör ett Haiku-anrop per klipp med 4 bilder och högst 600 tokens i svaret.

Med hela transkriptet blir valet ett anrop med högst 200 000 tokens in och 16 000 ut.

`config.blizzard_nordics.yaml` skickar också 4 bildrutor per kandidat med `llm.frames`.

### Smak, minne och exempel

Minnet kommer från `selection_memory` i `campaign/memory.py`. Det listar titlar på klipp som nådde gränsen för visningar och klipp som inte gjorde det. Det listar också klipp som Robin godkände och nekade, med orsak.

Smakfilen är handskriven text i `smak/<style>.md`. `load_taste` i `campaign/smak.py` läser den. Profilens `style` väljer fil. Bara `smak/gta.md` finns.

Smaken ur virala klipp byggs i två steg. `collect` i `campaign/viral.py` samlar kanalens Twitch-klipp och kampanjens bästa klipp från Content Rewards. Ett viralt klipp är här ett klipp som fått många fler visningar per dag än medianen.

Sedan mäter `analyse` i `campaign/taste.py` de största avvikarna med `campaign/vendor/reverse_video/measure.py`. Claude skriver högst 8 regler ur måtten. Smaken sparas i `klippdata/smak/<profil>.json`.

Smaken uppdateras i bakgrunden av `start_taste_refresh` i `campaign/pipeline.py`. Det sker i början av en körning, när smaken är äldre än 7 dagar.

`examples_block` i `campaign/prompts.py` lägger upp till 5 exempel och ett motexempel i kontexten. Motexemplet är det senast nekade klippet. Blocket har högst 3 200 tecken.

### Exempelklipp från Content Rewards

`campaign/examples.py` hämtar kampanjens bästa klipp och klippare från Content Rewards publika kampanjsida. Sidan är byggd i Next.js. Koden letar datan i texten `self.__next_f.push` i sidans HTML.

Koden läser fälten `topClips` och `topEarners`. Den läser också priset per land, som scoutens betyg använder. Den hämtar högst en gång per kampanj och timme.

### Den virala samlingen

`campaign/samling.py` samlar virala klipp från Content Rewards, Robins egna länkar och Apify. Apify är en tjänst som hämtar data från sidor som TikTok mot betalning. Varje klipp mäts två gånger.

Koden räknar farten som nya visningar per timme. Den jämför farten med liknande inlägg. Inlägg med hög kvot skrivs till `utvalda.txt`. Filen går direkt in i `python -m campaign viral vod`.

Kommandona heter `python -m campaign samla lagg-till`, `samla mat` och `samla lista`. Samlingen sparas i `klippdata/samling.db`.

`viral.add_link` i `campaign/viral.py` tar ett klipp från en länk som Robin ger. Den hämtar videon med yt-dlp, mäter klippet och raderar videon efteråt.

`python -m campaign viral vod` letar var i VOD:en de virala klippen kommer ifrån. Den jämför dem med appens egna klipp.

### General-lärandet

`refresh_general` i `campaign/samling.py` hämtar populära TikTok- och Shorts-klipp med Apify. Varje Apify-körning räknas i budgeten och får inte kosta mer än det som är kvar.

`run_round` i `campaign/larande.py` anropar `refresh_general` först i varje lärorunda. Ett fel där stoppar inte rundan. Sedan läser `general_posts` klippen, och rundan jämför dem med kampanjens klipp.

### Lärorundan

`run_round` i `campaign/larande.py` jämför de bästa och sämsta klippen efter visningar per dygn. Den kräver minst 30 klipp med mått.

Rundan ändrar kampanjprofilen själv. Den kan ändra längd, `cold_open`, rubrikstil och lägga till upp till 3 hashtags. Varje ändring loggas och kan ångras.

Rundan körs efter en lyckad smakuppdatering, alltså i början av en körning. Den körs bara när smaken är äldre än 7 dagar. `docs/klipp/OMBYGGNAD.md` punkt 14 säger att den körs efter en körning. Koden gör alltså inte som docs säger.

### Kostnad

Priserna står i `priser.yaml`, hämtade 2026-11-11. De gäller USD per miljon tokens.

`claude-sonnet-5-5` kostar 2,00 in och 10,00 ut. Cacheläsning kostar 0,10 och cacheskrivning 2,50.

`claude-haiku-5-5` kostar 0,10 in och 0,50 ut. Över 100 000 tokens i prompten kostar den 0,50 in och 2,50 ut.

`claude-opus-5-5` kostar 4,00 in och 20,00 ut.

Berget kostar 0,0022 USD per minut ljud enligt `priser.yaml`. Lokal transkribering kostar inget och loggas inte.

En modell som saknas i `priser.yaml` räknas som 8 in och 40 ut. Det står i `FALLBACK_PRICE` i `campaign/budget.py`, så att spärren hellre stoppar för tidigt.

Budgeten loggas i tabellen `usage` i `klippdata/budget.db`. Tabellen har åtta kolumner: tid, modell, syfte, fyra tokenantal och kostnad. Den har inget körnings-id.

Månaden och dygnet räknas på UTC-datum i `campaign/budget.py`. Schemat i `campaign/schedule.py` och hämtningen av visningar räknar i stället svenskt dygn.

Taket är 200 USD per månad och 10 USD per dag. Det står i `campaign/config.py`, och värdena går att ändra med `BUDGET_USD_PER_MONTH` och `BUDGET_USD_PER_DAY`. Apify räknas mot samma tak.

`campaign/estimate.py` antar 0,30 USD i Claude-kostnad per körning. Det är ett antagande i koden, inte en mätning. Docstringen säger själv att det är ett antagande.

Samma fil har en mätning för Berget. En VOD på 4 timmar tog cirka 8 minuter och kostade 0,46 euro.

Bergets pris finns alltså på två ställen, och de ger olika siffror. `campaign/estimate.py` räknar 0,46 euro gånger 1,08, alltså cirka 0,50 USD för 4 timmar. Med Claude blir det cirka 0,80 USD.

Appens skattning använder i stället `_berget_price` i `campaign/api.py`. Den läser 0,0022 USD per minut ur `priser.yaml`. Då kostar 4 timmar cirka 0,53 USD, och med Claude cirka 0,83 USD.

Båda summorna bygger på antagandet 0,30 USD för Claude.

Den verkliga kostnaden per körning är okänd. Ingen mätning finns i `docs/klipp/`. Antalet tokens in per valanrop och bildernas tokens står inte i koden.

`campaign/estimate.py` räknar 1,08 USD per euro. `priser.yaml` räknar 1,10. De två filerna använder alltså olika kurs.

## 4. Teknikstack

### Python

Paketet heter `clipsmith-ai` version 0.3.0 i `pyproject.toml`. Det kräver Python 3.11 eller nyare och paketerar både `src/clipsmith` och `campaign`. Kommandot `clipsmith` är en Typer-app.

API:t är FastAPI och uvicorn. Databasen nås med SQLAlchemy 2 i clipsmith och med `sqlite3` direkt i kampanjlagret.

Viktiga grundberoenden är faster-whisper, twitch-dl, anthropic, httpx och pydantic. OpenCV är extran `vision`, och yt-dlp är extran `viral`.

`requirements-campaign.txt` lägger till `mcp`, rapidocr, scipy, Pillow, OpenCV och yt-dlp.

`chat-downloader` står i `pyproject.toml` men används inte i någon Python-fil.

### Program utanför Python

ffmpeg och ffprobe måste finnas på PATH. `scripts/start.sh` kontrollerar dem. ffmpeg gör nästan allt videoarbete: hopslagning, ljudmätning, bildrutor, klippning, overlay och undertext.

Nya ffmpeg-anrop som kodar video får `-threads 4`, enligt CLAUDE.md. clipsmiths kodning i `_video_encode_args` har det.

### Webben

Webben använder Next.js 16, React 19, Tailwind 4 och shadcn. Pakethanteraren är pnpm. Tester körs med vitest.

`NEXT_PUBLIC_DEMO=1` visar påhittad data ur `web/lib/demo/` i stället för API:t.

### Så körs appen lokalt

Enligt projektets minne körs API:t och webben som launchd-tjänster från huvudmappen. launchd är macOS system för tjänster som startar själva. Plistfilerna ligger i `~/Library/LaunchAgents/`, utanför repot.

En sökagent läste där att API:t körs med `clipsmith serve` på 127.0.0.1:8000. Webben körs med `next dev` på port 3000, alltså i utvecklingsläge.

Båda plistfilerna har `RunAtLoad` och `KeepAlive` satta till sant och `ThrottleInterval` satt till 10. Tjänsterna startar alltså när launchd laddar dem och startas om när de stannar. launchd väntar minst 10 sekunder mellan omstarter.

I verkligheten körs appen alltså med launchd och inte med Docker. Docker-vägen är den som README beskriver.

API:t kör inte `alembic upgrade head`. Tabellerna skapas av `Base.metadata.create_all` i `src/clipsmith/db/session.py`.

Ingen kod sänker API:ts prioritet. Ingen `os.nice` eller `setpriority` finns i `src/` eller `campaign/`. Plistfilerna sänker inte heller prioriteten.

`scripts/start.sh` är ett annat sätt att starta. Det skapar `.venv`, installerar beroenden och startar API:t och `pnpm dev`.

### Docker

`Dockerfile` bygger på `python:3.11-slim` med ffmpeg. Den installerar `.[server,vision]` och kampanjkraven.

Containern startar som root. `scripts/docker-entrypoint.sh` ger tomma monterade mappar till användaren `clipsmith` med uid 1000. Sedan byter skriptet till den användaren med `setpriv`.

Volymerna är `work`, `out`, `data` och `klippdata`. Startskriptet `scripts/start_server.sh` kör `alembic upgrade head` och sedan uvicorn.

Ingen Whisper-modell finns i avbilden. Med lokal transkribering laddar faster-whisper ner modellen första gången till `HF_HOME=/app/data/models`. Den mappen ligger på volymen `data/`, så modellen sparas mellan starter.

Både `Dockerfile` och `docker-compose.yml` har en healthcheck mot `/health` var 30:e sekund.

`web/Dockerfile` bygger webben som `standalone`. Bygget tar bort en automatisk middleware, annars fångar Next.js anropen till `/api` före proxyn.

`docker-compose.yml` har tjänsterna `api` och `web`. Portarna öppnas bara på 127.0.0.1. Webben startar först när API:ts healthcheck är grön.

Nycklar som sparas i appen hamnar i `data/.env`, via `KLIPP_ENV_FILE`. API:t litar på webbens proxy bara från nätet `172.29.0.0/24`, enligt `TRUSTED_PROXY_NET`. Compose ger nätet en fast adress för det. `docker-compose.release.yml` använder färdiga avbilder från ghcr.io. `docker-compose.observability.yml` startar OpenTelemetry, Jaeger, Prometheus och Grafana.

### Säkerhet

Middleware `_local_guard` i `src/clipsmith/api/app.py` släpper bara Host-namnen localhost, 127.0.0.1 och [::1], plus `ALLOWED_HOSTS`. En skrivning med Origin måste komma från `CORS_ORIGINS`.

`verify_api_key` i `src/clipsmith/api/deps.py` kräver nyckel bara när `CLIPSMITH_API_KEY` är satt. Läsningar kräver ingen nyckel.

Nycklarna ligger i `.env`. Appen kan skriva dit via `PUT /campaign/keys` i `campaign/keys.py`, bara från localhost.

### Miljövariabler

Här står bara namnen. clipsmith läser `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CLIPSMITH_API_KEY`, `DATABASE_URL`, `CORS_ORIGINS` och `ALLOWED_HOSTS`.

Kampanjlagret läser bland annat `KLIPP_ROOT`, `KLIPP_REVIEW_MODEL`, `KLIPP_SELECTION`, `KLIPP_ENCODER`, `KLIPP_REPLIKER`, `TRANSCRIBE_ENGINE`, `BERGET_API_KEY`, `LOCAL_WHISPER_MODEL` och `APIFY_TOKEN`. Plattformarna har egna nycklar för TikTok, YouTube och Instagram.

Två läsare läser `.env`. clipsmith använder pydantic-settings, och kampanjlagret använder python-dotenv. Mallar finns i `.env.example` och `env.klipp.example`.

### CI

`.github/workflows/ci.yml` körs vid push till dev och main och vid varje PR. Jobben körs samtidigt.

Jobben är gitleaks, lint med ruff och mypy, tester i fyra delar, webben och säkerhet med bandit och pip-audit. Webbjobbet kör `tsc`, vitest och `next build`.

`slow.yml` kör ett långsamt formatprov när vissa filer ändras. `e2e.yml` körs bara för hand. `release.yml` bygger Docker-avbilder vid en tagg.

Testerna är 29 filer i `tests/` och 99 filer i `tests_campaign/`. Webben har 32 vitest-filer.

## 5. Datamodell och var saker sparas

### Mappar

Kampanjlagret bygger sina mappar från `KLIPP_ROOT` i `campaign/config.py`. clipsmith läser `work_dir` och `out_dir` från sin config, relativt arbetsmappen. Mapparna stämmer bara när processen startas i `KLIPP_ROOT`.

`work/<vod>/` har VOD:en och allt som räknas fram ur den. Där finns `<vod>.mp4`, `transcript.json`, `chat.json`, `twitch_clips.json`, `webcam_rect.json`, `audio_rms_v2.json`, `candidates.json`, `repliker.json` och `picks.json`.

`out/<vod>/run_<id>/` har råklippen, ordfilerna och `picks.json` för en körning i väg B. Undermappen `klara/` har de färdiga klippen och deras caption.

`out/upload/` har egna videor och utkast.

`klippdata/` har kampanjlagrets databaser och JSON-filer.

### clipsmiths databas

clipsmiths databas är SQLite i `work/clipsmith.db`, enligt `src/clipsmith/api/app.py`. `DATABASE_URL` kan byta den. Tabellerna står i `src/clipsmith/db/models.py`.

Tabellen `runs` har körningens id, VOD, status, steg och fel. Tabellen `clips` har filnamn, titel, tider, poäng och godkännande. Tabellen `pipeline_events` har varje stegs förlopp.

Väg B skriver också hit, med clipsmiths `_emit` och `_harvest_clips` från `src/clipsmith/api/worker.py`.

### Klipploggen

Klipploggen är SQLite i `klippdata/klipp.db`. Klassen `ClipLog` i `campaign/cliplog.py` äger den.

Tabellen `clips` har klippets tider, titel, rubrik, format, caption, status, problem, varningar, granskning, poäng och orsak vid nej. Listor sparas som JSON-text.

Tabellen `runs` har metadata om körningen, till exempel kampanj, spel, fokus och källa. Tabellen `projects` samlar egna filer per kampanj.

Tabellen `posts` har ett inlägg per klipp, plattform och konto. Den har länk, visningar, gillningar och utbetalning. Tabellen `post_views` har historiken över visningar.

Andra tabeller i samma fil är `scheduled_posts`, `tiktok_uploads`, `youtube_uploads`, `instagram_uploads`, `chats`, `chat_hits`, `profile_changes` och tabellerna för scout.

Nya kolumner läggs till vid start. Migreringar använder `PRAGMA user_version`. En säkerhetskopia görs före migreringen.

### Andra filer

`klippdata/budget.db` har kostnaden per anrop. `klippdata/samling.db` har den virala samlingen från `campaign/samling.py`.

`klippdata/viral/` har virala klipp per kampanj. `klippdata/smak/` har smaken per kampanj.

Token för kontona ligger i `klippdata/tiktok_accounts.json`, `youtube_accounts.json` och `instagram_accounts.json`. Docstringarna säger att filerna har rättigheten 600.

`klippdata/preferences.json` har appens val. `klippdata/live.json` har inställningarna för live-läget.

## 6. Kända svagheter

### Markörer i koden

En grep efter TODO, FIXME, XXX och HACK i spårad kod gav inga träffar.

Fyra kommentarer börjar med `shortcut:`. I `campaign/runinfo.py` vet klipploggen inte körningens id. Två körningar av samma VOD och kampanj delar då klipp i projektvyn.

I `campaign/versions.py` räknas syskon utan VOD-tider inte när en variant väljer nytt snitt.

I `web/components/CampaignDetailClient.tsx` får chatten i General bara några fält. I `web/lib/api.ts` läses inställningarna en gång per sidladdning.

### Troliga buggar, inte provade

Transkriptets överlapp tas inte bort i väg A. `_merge_segments` i `src/clipsmith/transcription/transcriber.py` jämför med bitens egen start. Talet i överlappet kommer då två gånger. `campaign/local_whisper.py` sätter därför överlappet till 0.

I samma fil sparar bitläget språket `auto` i stället för det upptäckta språket.

`POST /clips/{id}/publish` i `src/clipsmith/api/routes/publish.py` letar klippet i `out/<filnamn>`. `files.py` letar i `out/<vod>/<filnamn>`. Uppladdningen hittar troligen inte filen.

`process_vod` skickar inte videons slut till `select_clips`. I väg A kan ett klipp då sluta efter videons slut.

`_resolve_quality` i `src/clipsmith/twitch/downloader.py` saknar 30-bildersvarianter. En VOD med bara 1080p30 eller 720p30 kan då falla till 480p. Det gäller väg A.

`clip_file` i `campaign/schedule.py` kör ingen kontroll av captionen. Ett förbjudet ord som läggs till efter ja stoppar då inte en schemalagd uppladdning. Instagram kör `check_caption` igen i `campaign/instagram_api.py`.

### Halvfärdigt

Instagram är inte bekräftat mot ett riktigt konto, enligt docstringen i `campaign/instagram.py`. Schemaläggning, text per konto och förnyelse av token saknas.

TikTok kan bara direktposta som `SELF_ONLY` tills TikTok har granskat appen. Om appen är granskad i dag är okänt.

Instagram-visningar hämtas inte av `campaign/visningar.py`.

Läget `face` för reframe är inte byggt.

`checkpoint.enabled` i config läses aldrig. `--resume` gäller bara de tre första stegen, och bara i `clipsmith run-vod`.

`_build_signal_breakdown` i `src/clipsmith/api/worker.py` fyller fältet `signal_breakdown`. Den delar poängen lika mellan signalerna. Analytics bygger alltså på påhittade bidrag.

Spanska rester finns kvar från originalet. Exempel är hype-orden i `config.yaml`, titeln "Momento destacado" och fältet `title_es`.

Molnkoden för Azure och Google Drive finns kvar i `src/clipsmith/cloud/`. CLAUDE.md säger att den inte ska användas.

### Risker

Chatten hänger på ett fast hash och ett publikt Client-ID i `src/clipsmith/twitch/chat.py`. Byter Twitch dem slutar steget fungera. Det finns ingen reserv.

Lärorundan ändrar kampanjprofilen utan Robins ja. Nya hashtags blir krav i `check_caption` för nya klipp.

Budgetspärren är inte atomisk. Den kontrollerar före anropet och loggar efter. Flera trådar kan anropa Claude samtidigt, så taket kan passeras med några anrop.

Live-läget har inget tak för antal toppar per stream, bara 60 sekunder mellan toppar och budgetens tak.

MCP-servern spärrar inte dyra eller publicerande verktyg i koden. Regeln står bara som text i beskrivningarna. Ett undantag finns: `chat_send` har flaggan `confirm` för dyra sökningar, och appens chatt-API kräver den.

`campaign/examples.py` hänger på formatet på Content Rewards publika sida. Byter sidan format får appen inga exempelklipp och inga kampanjpriser.

`campaign/scout.py` hänger på ClippingAlphas MCP utan inloggning. Docstringen säger att ett riktigt sökresultat inte gick att se när koden byggdes. Alla fält läses därför med reserv.

Värdet `selector.WINDOW_PRE_S` ändras för hela processen under valet. clipsmiths `POST /runs` har inget lås och får inte köras samtidigt, enligt kommentaren i `campaign/pipeline.py`.

clipsmith är inte längre fristående. `src/clipsmith/llm/__init__.py` och `src/clipsmith/api/app.py` importerar `campaign`. `campaign` importerar privata namn som `_emit` och `_harvest_clips`. Det gör `git pull upstream` svårare.

Gamla commits har en känd hemlighet, enligt en kommentar i `ci.yml`. gitleaks skannar bara filerna, inte historiken.

### Flaskhalsar

Allt i en körning går i följd. Valet gör upp till 20 Claude-anrop efter varandra. Klippningen gör ett ffmpeg-anrop per klipp.

Varje klipp kodas två gånger, först som råklipp och sedan i finish.

Lokal transkribering är tyngst. `campaign/estimate.py` antar cirka 60 minuter för 4 timmar VOD med `small`. Det är inte mätt.

Bara en körning åt gången går. Live-toppar köar.

Hela transkriptet och chattsökningen använder ingen prompt caching.

### Dubbel logik

`make_clips` i `campaign/pipeline.py` gör om stora delar av clipsmiths orkestrering. Väg A och väg B ger därför olika val.

Klippning finns på flera ställen: `cut_picks`, `campaign/chat.py`, `campaign/efterlikna.py`, `campaign/formatjobb.py` och live-läget.

Webben har sex egna fetch-hjälpare med nästan samma felhantering: `api.ts`, `generalApi.ts`, `liveApi.ts`, `overviewApi.ts`, `cleanupApi.ts` och `uploadsApi.ts`.

### Kvalitet och tester

mypy och bandit kör bara på `src/`. `campaign/` typkontrolleras inte och säkerhetsskannas inte.

`ruff format --check` körs inte i CI. Ingen eslint körs för webben.

Webben har inga komponenttester, inga Cypress-tester och inga egna stories.

Stora filer är svåra att ändra. Exempel är `campaign/api.py` med 1 140 rader, `campaign/profiles_api.py` med 1 055 rader och `web/components/PublishDialog.tsx` med 1 229 rader.

### Docs som inte stämmer med koden

`docs/klipp/BYGGPLAN.md` bockar bara av punkt 6, 10, 11 och 13. `docs/klipp/OMBYGGNAD.md` säger att alla 14 punkter är gjorda eller strukna.

Repots CLAUDE.md säger fem signaler, men koden har sex. Den säger att `DIRECT` används för SSE, men webben använder inte SSE. Den säger att startsidan pollar körningar, men den visar översikten.

`FORTSATT.md` från november 2026 säger att 33 tester ska gå igenom. Siffran är gammal.

Originalets docs i `docs/` beskriver molnläget med Azure, som forken inte använder. `CHANGELOG.md` säger inget om kampanjlagret.

### Okänt

Den verkliga kostnaden per körning är okänd. Hur många körningar live-läget gör per stream är okänt.

Om den säkra zonen för undertexten är mätt mot TikTok är okänt, enligt `docs/klipp/OMBYGGNAD.md` punkt 7.

Om faster-whisper kör trådarna parallellt med en delad modell är okänt.

## 7. Förslag på förbättringar

Förslagen är sorterade så att störst nytta och minst svårighet kommer först.

### Mät kostnaden per körning

Nytta: stor. Svårighet: lätt.

Budgeten loggar redan varje anrop med `purpose`. Lägg till en kolumn för körningens id i tabellen `usage` och visa summan per körning. Webben har redan komponenten `CostByPurpose.tsx`, som kan visa summan. Då kan antagandet 0,30 USD i `campaign/estimate.py` bytas mot en mätning. Bygger på fyndet att kostnaden per körning är okänd.

### Kör valanropen samtidigt

Nytta: stor. Svårighet: lätt till mellan.

`select_clips` väntar på varje svar innan nästa fråga. Anropen är oberoende av varandra. Med några samtidiga anrop blir valet flera gånger snabbare. Bygger på flaskhalsen med upp till 20 anrop i följd.

### Kontrollera captionen igen före schemalagd uppladdning

Nytta: stor. Svårighet: lätt.

Låt `clip_file` i `campaign/schedule.py` köra `check_caption`, som Instagram redan gör. `approval_problems` i `campaign/rules.py` går också att använda. Då kan ett förbjudet ord inte slinka igenom. Bygger på den troliga buggen i steg 15.

### Låt lärorundan föreslå i stället för att ändra

Nytta: stor. Svårighet: lätt till mellan.

Lärorundan ändrar profilen själv i dag. Spara ändringen som ett förslag som Robin godkänner. Loggen i `profile_changes` finns redan. Bygger på risken med lärorundan.

### Spärra dyra och publicerande MCP-verktyg i koden

Nytta: mellan. Svårighet: lätt.

Verktygen är redan märkta med `PAID` och `OUT` i `campaign/mcp_server.py`. Låt dessa verktyg kräva en bekräftelse från appen. Bygger på risken att regeln bara är text.

### Prompt caching i Brain

Nytta: mellan. Svårighet: lätt.

Lägg `cache_control` på systemprompten i `Brain.ask`. Det sänker kostnaden för chattsökningen och hela transkriptet, som skickar samma text många gånger. Bygger på fyndet att Brain saknar caching.

### Egna väntetider för omförsök i Brain

Nytta: liten till mellan. Svårighet: lätt.

`campaign/brain.py` förlitar sig på SDK:ns 2 omförsök. SDK:n väntar från 0,5 upp till högst 8 sekunder mellan försöken. Vid längre överbelastning kan ett anrop ändå misslyckas, och då hoppas repliker eller granskning över. `AnthropicProvider` väntar i stället 5, 15 och 30 sekunder via `src/clipsmith/llm/retry.py`.

Återanvänd samma väg i Brain. Se till att `BudgetExceeded` aldrig försöks om. Bygger på fyndet att Brain saknar egna väntetider.

### Gör budgetspärren atomisk

Nytta: mellan. Svårighet: mellan.

Reservera en uppskattad kostnad före anropet och rätta den efter. Då kan flera trådar inte passera taket. Bygger på risken med budgetspärren.

### Ta bort eller laga döda vägar i clipsmith

Nytta: mellan. Svårighet: lätt.

Väg A har flera troliga buggar: överlappet i transkriptet, sökvägen i `publish.py`, videons slut och kvalitetslistan. Appen använder inte väg A. Antingen lagas buggarna med tester, eller så tas vägen bort ur docs och CLAUDE.md. Bygger på listan över troliga buggar.

### Ett tak för live-läget

Nytta: mellan. Svårighet: lätt.

Lägg ett tak för antal körningar per stream i `campaign/live.py`. Varje topp är en hel körning med Claude. Bygger på risken utan tak.

### Kör API:t med låg prioritet

Nytta: mellan. Svårighet: lätt.

CLAUDE.md vill att tunga körningar går med låg prioritet. API:t kör körningarna i sin egen process, men inget sänker prioriteten. Starta tjänsten med `taskpolicy` eller sätt `os.nice` vid start. Bygger på fyndet om launchd och prioritet.

### Typkontroll och säkerhetsskanning av campaign

Nytta: mellan. Svårighet: mellan.

Lägg `campaign/` till mypy och bandit i `ci.yml`. Det mesta av appens kod ligger där. Börja med varningar och gör dem till fel stegvis. Bygger på fyndet om CI.

### Rätta docs som inte stämmer

Nytta: mellan. Svårighet: lätt.

Uppdatera CLAUDE.md om signaler, SSE och startsidan. Bocka av `BYGGPLAN.md` så att den stämmer med `OMBYGGNAD.md`. Rätta texten om lärorundan. Bygger på avsnittet om docs.

### En gemensam fetch-hjälpare i webben

Nytta: liten. Svårighet: lätt.

Flytta `generalApi.ts`, `liveApi.ts`, `overviewApi.ts`, `cleanupApi.ts` och `uploadsApi.ts` in i `api.ts`. Kommentaren i `overviewApi.ts` och `cleanupApi.ts` säger att spärren som gjorde dem nödvändiga gällde till etapp 4 av lärandet. Bygger på fyndet om dubbel logik i webben.

### Gör körningar tåliga mot omstart

Nytta: mellan. Svårighet: svår.

En omstart av API:t dödar körningen. Kör körningen i en egen process eller kö, och låt den fortsätta från cachefilerna i `work/<vod>/`. Bygger på risken med BackgroundTasks.

### Flera körningar samtidigt

Nytta: mellan. Svårighet: svår.

Bara en körning åt gången går. Det kräver att `selector.WINDOW_PRE_S` slutar vara globalt och att låset blir per resurs. Bygger på flaskhalsen och det globala tillståndet.

### Mindre beroende mellan clipsmith och campaign

Nytta: liten till mellan. Svårighet: svår.

`src/clipsmith/` importerar `campaign`, och `campaign` importerar privata namn ur clipsmith. Ge clipsmith publika krokar som kampanjlagret kopplar in. Då blir `git pull upstream` lättare. Bygger på risken med beroendena.

### Dela upp de stora filerna

Nytta: liten. Svårighet: mellan.

Dela `campaign/api.py`, `campaign/profiles_api.py` och `web/components/PublishDialog.tsx` i mindre delar. Det gör ändringar säkrare. Bygger på listan över stora filer.

### Apple-GPU för lokal transkribering

Nytta: okänd. Svårighet: mellan.

Lokal transkribering kör på CPU på en Mac. En motor med stöd för Apples GPU kan bli snabbare. Ingen mätning finns, så nyttan är okänd. Bygger på fyndet om `_detect_device`.

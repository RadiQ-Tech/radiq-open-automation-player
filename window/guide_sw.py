"""The User Guide in Kiswahili: the same pages as help_windows.GUIDE (same ids, same links). The menus and
buttons keep their English names, as the window shows them."""

TITLE = "Mwongozo wa RadiQ Player"
SEARCH = "Tafuta, mfano jingle, stream, mic"
LANGUAGE = "Lugha"

GUIDE = [
    ("start", "Kuanza", """
<p>RadiQ Player ni programu ya kuendesha vituo vya redio kiotomatiki (automation player).</p>
<p>Ni programu mbili: <b>engine</b> (injini), inayopiga redio, na <b>dirisha</b> hili, linaloiongoza.
Ukifungua dirisha, linawasha engine; ukilifunga, engine inazimika pia, na ukilifungua tena hakuna kinachopigwa
mpaka ubonyeze Play. Dirisha likikwama, muziki unaendelea (na baada ya kukwama au umeme kukatika engine
inaendelea kupiga pale ilipokuwa).
(Ili engine iendelee kupiga bila dirisha, zima <i>Close the engine when I close the window</i> katika
<a href="page:options">Settings › Options › General</a>.)</p>
<p> Ili redio ianze kupiga mara tu kompyuta inapowashwa,
washa <i>Start with Windows</i> katika <a href="page:options">Settings › Options › General</a>: player
inafunguka yenyewe na kuwasha engine. <i>Resume playback</i> (imewashwa mwanzoni) inaendelea kupiga ilipofikia
baada ya kuwashwa upya, hitilafu au umeme kukatika, ikiwa ilikuwa inapiga. <i>Keep this PC awake while the
player runs</i> (imewashwa mwanzoni) inazuia Windows kulaza kompyuta (sleep) au kuzima skrini yenyewe wakati engine
inafanya kazi: kompyuta iliyolala haipigi chochote na inakosa matangazo.</p>
<p>Dirisha nalo lina mlinzi (watchdog). Ukiwasha <i>Restart the player if it crashes or hangs</i>
(imezimwa mwanzoni; <a href="page:options">Settings › Options › General</a>), dirisha likikwama, au likiganda
kwa sekunde 45, linafunguliwa tena lenyewe (muziki haugusiwi; mstari wa chini unaeleza). Ukilifunga mwenyewe,
linafungwa kila mara. Ukifungua RadiQ Player
ikiwa tayari imefunguliwa, dirisha lililo wazi linaletwa mbele.</p>
<p>Katika <a href="page:options">Settings › Options › General</a>: <i>Minimise to the system tray on
close</i> (imezimwa mwanzoni) inaficha dirisha kwenye system tray badala ya kulifunga: bofya alama yake kwenye
tray kulifungua, au bofya kulia › <i>Close the window</i> (pia <i>File › Close the window</i>, Ctrl+Q) kulifunga
kabisa. Likiwa kwenye tray, tahadhari kabla ya tukio la muda inaonekana huko pia.</p>
<ol>
<li>Ongeza folda za muziki: <i>Library › Music folders…</i> Maktaba husomwa chinichini.</li>
<li>Weka nyimbo kwenye <a href="page:queue">foleni</a>, au acha <a href="page:music">ratiba ya muziki</a> iijaze.</li>
<li>Bonyeza <b>Play</b>.</li>
</ol>"""),
    ("onair", "Hewani", """
<p>Juu ya dirisha kuna wimbo ulio hewani, umefika wapi, kinachofuata, saa na tukio lijalo la muda. Kibao
kinaonyesha PLAYING, PAUSED au STOPPED; kinakuwa chekundu na DEAD AIR <a href="page:silence">kengele ya
ukimya</a> inapolia, na ENGINE OFFLINE dirisha lisipoifikia engine.</p>
<p><b>Play</b>, <b>Pause</b>, <b>Stop</b> na <b>Next</b> (vitufe vya chini kushoto, picha tu: elekeza kipanya juu yake kuona jina) zinaongoza foleni (Stop inaweza kuuliza kwanza:
Options › General › Ask first). Play inawaka wakati inapiga, Pause (rangi ya machungwa) ikiwa imesimamishwa
kwa muda; wimbo uliosimamishwa unaendelea pale ulipoishia. Kando yake, <b>Repeat playlist</b> (kila
kilichopigwa kinarudi mwisho wa foleni) na <b>Repeat track</b> (wimbo ulio hewani unarudiwa tena na tena;
Next inaenda wimbo unaofuata). Matukio ya muda na voice tracks hayarudiwi, wala nyimbo zinazochaguliwa na
music scheduling (inachagua mpya yenyewe). Kisanduku cha crossfade
kinaweka nyimbo zipishane kwa sekunde ngapi (0 = bila pengo). Matangazo na
chochote kinachopigwa na tukio la muda husikika hadi mwisho: hakuna crossfade wala mix point, kinachofuata huanza kimoja kikiisha;
tangazo baada ya wimbo husubiri wimbo ufifie kwanza. Sauti (volume) ni ya kompyuta hii tu, si ya
stream; bofya spika kuzima sauti na tena kuirudisha (stream inaendelea).</p>
<p>Kando ya mita ya sauti, <b>LIM</b> inaonyesha limiter inapunguza redio kiasi gani ili chochote kisizidi
-1 dBFS: rangi ya machungwa mara kwa mara ni kawaida; nyekundu (zaidi ya dB 6) maana yake muziki uko juu
mno: punguza loudness target katika <a href="page:options">Options › Sound › Files</a>.</p>
<p>Mstari wa chini unaonyesha stream, mic, kadi ya sauti, engine na toleo.</p>"""),
    ("queue", "Foleni", """
<p>Foleni ni kinachopigwa baadaye, cha juu kwanza, na saa kila kimoja kinatarajiwa hewani (<i>Starts</i>).
<i>File › Add files…</i> (Ctrl+O) inaongeza mwishoni, <i>Play next…</i> (Ctrl+Shift+O) inaweka faili mbele.
Playlist (.m3u, .m3u8, .pls) zinafunguliwa kuwa nyimbo zake. Chagua mistari na ubonyeze Delete kuiondoa.</p>
<p>Wimbo ulio hewani ni mstari wa kwanza, wa kijani, wenye ■ ya kusimamisha. Bofya ▶ kwenye mstari mwingine
wowote, au ubofye mara mbili, kuupiga sasa hivi (wimbo ulio hewani unafifia haraka). Buruta nyimbo au folda nzima kwenye foleni
kutoka <b>Files</b>, <b>Library</b> au Windows Explorer: zinaingia pale unapoziachia (mstari unaonyesha
wapi); folda inaleta nyimbo zake zote, kwa mpangilio wa majina.</p>
<p><b>Files</b> (kando ya Library) inaonyesha folda za kompyuta hii: chagua moja kuona nyimbo zake, au andika
kwenye utafutaji kupata nyimbo ndani yake na folda zake zote ndogo. Bofya wimbo mara mbili, tumia
<i>Add to queue</i> au <i>Play next</i>, au uuburute. Inafunguka kwenye folda uliyotumia mwisho.</p>
<p>Kichupo cha <b>Log</b> (kando ya Foleni) kinaonyesha kilichotokea, kipya kwanza: player na engine
kuanza, kila wimbo hewani, mic, matukio, matatizo (kwa rangi nyekundu). <i>Show</i> inachagua aina moja;
andika kutafuta mstari.
<i>Show › Played</i> ni orodha ya vilivyopigwa: kila wimbo ulipoanza, jina lake na tukio
ulilopigwa ndani yake.</p>
<p>Ukimya mwanzoni na mwishoni mwa kila faili unaondolewa, na kila faili linapigwa kwa ukubwa sawa wa sauti,
pamoja na limiter ili chochote kisizidi -1 dBFS (<a href="page:options">Options › Sound › Files</a>). Hapo
pia, <b>On-air processor</b> (Gentle, Standard, Loud) inasawazisha redio nzima katika bendi tatu (besi, sauti ya
mtangazaji, treble); iache off kama stream au transmitter yako tayari ina processor.</p>
<p><b>Cue points…</b> inaonyesha umbo la sauti (waveform) la wimbo: bofya juu yake kuweka wimbo unaanzia
wapi (cue in), wimbo unaofuata unaingia wapi (mix) na unaishia wapi (cue out); gurudumu la kipanya
linakuza. <b>Level</b> inaongeza au kupunguza sauti ya faili moja. Ukiweka headphones
(<a href="page:options">Options › Sound › Output</a>), vitufe vya <i>Listen</i> vinapiga wimbo kuzunguka kila
alama, na kubofya kulia juu ya waveform kunapiga kuanzia hapo. Wimbo ulio kwenye folda za muziki usio na
alama ya mix yake unachanganywa pale sauti yake inapoanza kufifia, na wimbo unaoanza kwa sauti ndogo
(unaoingia taratibu) huanza hadi sekunde 4 mapema, ili sauti yake kamili ifike wimbo uliotangulia unapofifia
(<a href="page:options">Options › Sound › Files</a>, <i>Quiet intros sooner by</i>).</p>"""),
    ("library", "Maktaba", """
<p>Kichupo cha Library kinaorodhesha kila faili la sauti kwenye folda za muziki na folda zake ndogo, pamoja
na taarifa zake (tags). Andika maneno kwenye utafutaji kupata nyimbo kwa msanii, jina, albamu au folda;
kisha <i>Add to queue</i> au <i>Play next</i>. <i>Library › Rescan</i> inasoma folda tena (faili
zisizobadilika zinarukwa).</p>
<p>Ukihamia kutoka player nyingine: <i>Library › Import cue points…</i> inaleta alama za cue in, mix na cue out
za RadioBOSS kutoka kwenye database yake. RadioBOSS iliyo kwenye kompyuta hiyo hiyo inapatikana yenyewe; kutoka
kompyuta nyingine, nakili <b>tracks.db</b> yake (ndani ya %APPDATA%\\djsoft.net huko, RadioBOSS ikiwa imefungwa)
na uichague kwa <i>Browse…</i>: nyimbo zilizo kwenye folda nyingine zinapatikana kwa jina la faili kwenye folda za
muziki. Za mAirList hazihitaji kuletwa: faili lake la .mmd lililo kando ya kila wimbo husomwa lenyewe. Alama
zilizowekwa kwenye RadiQ Player zinatangulia.</p>
<p><b>Song rules…</b> inaweka kwa nyimbo zilizochaguliwa <b>mzunguko</b> wake (rested: hauchaguliwi kamwe;
light, normal, heavy, power: unarudi mara ngapi), <b>kasi</b> yake (slow, medium, fast) na <b>hisia</b>
(mood: chagua kwenye orodha, kama Love, Worship au Party, au <i>Other mood…</i> kuandika yako) kwa ajili ya
<a href="page:music">ratiba ya muziki</a>.</p>"""),
    ("music", "Ratiba ya muziki", """
<p>Ratiba ya muziki ikiwashwa, engine inajaza foleni yenyewe, kwa hiyo hakuna ukimya hewani.</p>
<ul>
<li><b>Categories</b> (makundi) ni folda za nyimbo (Bongo, Injili, Jingles…). Nyimbo zao zinatoka kwenye maktaba
ya muziki, kwa hiyo folda za kundi lazima ziwe ndani ya music folders: isipokuwa, OK inakuuliza uiongeze
(vinginevyo kundi linabaki tupu, "0 songs ⚠ not in the music folders").</li>
<li><b>Clock</b> (saa ya muziki) ni mpangilio wa makundi ndani ya saa moja. <i>New…</i> inauliza jina lake
(chagua la kawaida, kama Morning au Drive time, au andika lako) na inapocheza: <b>saa</b> (zibofye kwenye
jedwali) na <b>siku</b> (kila siku, siku za kazi, wikendi au zako); jedwali la wiki linajazwa. <i>Edit…</i>
inazibadilisha. Kisha <i>Add</i> makundi yake kwa mpangilio yanavyopigwa (baada ya lililochaguliwa). Kundi moja haliwezi
kuwekwa mara mbili mfululizo (clock inazunguka, haiongezi kitu); likiwa na jingine katikati, linapigwa mara nyingi zaidi.</li>
<li>Jedwali la <b>wiki</b> linasema kila saa inatumia clock ipi.</li>
<li><b>Kanuni</b> zinatenganisha wimbo uleule na msanii yuleyule (kundi linaweza kuwa na zake). Kanuni za
kasi zinazuia nyimbo nyingi za kasi moja kufuatana, na zinaweza kuzuia wimbo wa taratibu kufuatwa moja kwa
moja na wa kasi; kanuni ya hisia (mood) inafanya hivyo kwa hisia. Clock inaweza kupendelea <b>hisia</b>
fulani (clock ya usiku yenye nyimbo za mapenzi, kwa mfano): katika saa zake hizo zinakuja kwanza. Ziweke alama
kwenye orodha ya <i>Moods</i> ya clock (hadi 8: hisia za kawaida, kisha zile za nyimbo zako), au <i>Other
mood…</i> kuandika yako.</li>
<li><b>Timing</b> (muda): karibu na tukio la muda lijalo (tangazo au kipindi, vya RadiQ pia), na ukitaka mwanzoni mwa saa,
nyimbo zinachaguliwa ili muziki ufike kwa wakati (kwa vipande vifupi vya kujaza kama inahitajika).</li>
<li><b>Start and stop the music on its own</b> (kwenye Rules, imezimwa mwanzoni): muziki unaanza wenyewe saa za
clock zinapoanza kwenye jedwali la wiki, na unasimama baada yake (wimbo wa mwisho unachaguliwa uishe wakati huo);
saa nyingine hazipigi kitu. Ukibonyeza Stop ndani ya saa za clock, unabaki umesimama hadi saa za clock inayofuata
zianze. Matukio ya muda bado yanapigwa muziki ukiwa umesimama.</li>
</ul>
<p>Matukio ya muda (matangazo na vipindi vya RadiQ pia) yanaingia kama kawaida na muziki unaendelea baada yake.
Ifungue kwa <i>Tools › Music scheduling</i>. Kuandaa saa kabla haijawa hewani, ona
<a href="page:plans">Kurekodi viunganishi mapema</a>.</p>"""),
    ("jingles", "Vitufe vya jingle", """
<p>Kichupo cha Jingles kina makundi ya vitufe 24: jingle za redio, za kipindi fulani, na kadhalika. Chagua
kundi juu; penseli iliyo kando yake inaongeza, inabadilisha jina, inahamisha au inafuta makundi (▶ kabla ya
jina la kundi: jingle yake moja inapigwa). F1 hadi F12 vinapiga vitufe kumi na viwili vya kwanza vya kundi
linaloonekana.</p>
<p><a href="page:online">RadiQ Online</a> ikiwa imeunganishwa, kundi linaweza kuwa la kipindi: katika <i>Add a
group</i> (au <i>Rename this group</i>) chagua kipindi juu kabisa kutoka ratiba ya vipindi ya RadiQ Online (jina lake linajazwa,
mfano "The Trend jingles"). Kipindi hicho kikianza, kundi lake linaonyeshwa lenyewe; kikiisha, kundi la kwanza
lisilo la kipindi linarudi. Siku za kipindi zinahesabiwa pamoja na muda wake: kundi la kipindi cha Jumamosi saa 3
asubuhi (09:00) linaonyeshwa Jumamosi tu, na orodha inaonyesha siku za kila kipindi (mfano "Mon–Fri 09:00 – 11:00",
"Sat 09:00 – 11:00"). Kundi lililotengenezwa kwa kipindi kisicho hewani sasa haliachwi likionyeshwa: unaambiwa
litaonyeshwa lini, na unaweza kulichagua kwenye orodha kuongeza vitufe vyake. Kundi unalochagua mwenyewe linabaki hadi kipindi kinachofuata kianze. <i>Show each
program's group while it is on air</i> kwenye penseli inazima hili.</p>
<p>Jingle inapigwa papo hapo juu ya muziki. Ibofye tena kuisimamisha. <b>Volume</b> ni sauti ya jingle za kundi
hilo (kila kundi lina yake), juu ya usawazishaji wa sauti (0 dB: sawa na muziki), na <b>Music dips</b> ni kiasi muziki (playlist)
unashuka wakati jingle inapigwa (0 = haushuki). Zote zinabadilisha jingle inayopigwa papo hapo.</p>
<p>Bofya kitufe kulia kuchagua faili lake, kulipa jina, rangi, au kuweka <b>volume</b> yake, <b>music dip</b>
yake (mfano muziki wa chini ya mtangazaji unaweza kushusha muziki zaidi), <b>loop</b> (inajirudia bila
pengo mpaka uibofye) au kuihamisha kundi lingine. Kitufe kinaonyesha kilichowekwa: ↻ loop, volume yake kwa
dB, ↓ music dip yake. <i>Playback › Stop all jingles</i> (au <b>Stop all</b>) inazisimamisha zote, katika
makundi yote.</p>"""),
    ("events", "Ratiba", """
<p><b>Ratiba</b> (Schedule) inapiga vitu kwa saa zilizowekwa, siku za wiki na tarehe zilizochaguliwa. Ina aina mbili za
vitu (safu ya <b>Type</b> inaonyesha ni ipi):</p>
<ul><li><b>Break</b>, <b>Program</b> na <b>Mention</b> zinatoka <a href="page:online">RadiQ Online</a> (au RadiQ Bridge,
inayozichukua kutoka RadiQ Online). Matangazo yanabukiwa huko, hivyo kila kitu kuhusu matangazo kinafanya kazi kwa hivi
tu: proof of play, matangazo yaliyokosa kupigwa baadaye, ukaguzi kabla ya kila break na rekodi za break. Zibadilishe ndani
ya RadiQ Online: sync inayofuata italeta mabadiliko.</li>
<li><b>Local</b>: vya kituo chenyewe, vilivyoongezwa hapa: habari, vitambulisho vya kituo, kipindi. Vinapigwa kwa saa zake
kama vingine, bila chochote kinachohusu matangazo.</li></ul>
<p>Kama bado hujaunganishwa na RadiQ Online, tab ya Schedule inaeleza matangazo yanatoka wapi, pamoja na <i>Link this
player</i> na <i>Join RadiQ Online</i>.</p>
<p>Jinsi kinavyoanza:</p>
<ul><li><b>Hard</b>: kwa wakati kamili; kinachopigwa kinafifishwa. Ukiweka alama kwenye
<i>Options › Schedule › After a break, carry on the song it cut</i> (imezimwa isipowashwa), wimbo uliokatwa unarudi
mara baada ya matangazo, kuanzia sekunde 2 kabla ya pale ulipokatwa (foleni inaonyesha "Carries on from 2:31"),
isipokuwa kama zilibaki chini ya sekunde 30 zake.</li>
<li><b>Soft</b>: baada ya wimbo unaopigwa kuisha.</li></ul>
<p>Kila break ya RadiQ Online inakaguliwa dakika 10 kabla (<i>Options › Schedule › Before a break</i>): kila faili litakalopigwa lipo
na linapigika hadi mwisho, na matangazo yake yote yamepakuliwa. Tatizo linaonekana kama
mstari mwekundu kwenye dirisha kuu (break ipi, baada ya muda gani, tangazo lipi na kwa nini), kwa wakati wa
kurekebisha, na linatumwa pia kwa watu walio kwenye ukurasa wa Silence alarm (barua pepe, SMS).
<b>Sync now</b> inaomba tena RadiQ Online tangazo ambalo halijapakuliwa.</p>
<p><b>Rekodi za break</b>: kila break ya RadiQ Online inarekodiwa kama ilivyorushwa, kuanzia sekunde 5 kabla hadi sekunde 5 baada (MP3,
MB chache), pamoja na matangazo yaliyomo na yalipoanzia: ushahidi kwa mteja kwamba tangazo lake lilirushwa.
<i>Tools › Break recordings…</i> inazionyesha kwa siku (Listen, Open the folder); kwenye <i>Ads today</i>, bofya kulia tangazo ›
<b>Listen to its break</b>. Matangazo yanaitwa kwa majina ya RadiQ Online; elekeza kipanya juu yake kuona kila
moja linaanzia wapi kwenye rekodi. Break inayoanza wakati nyingine inapigwa iko kwenye rekodi hiyo hiyo, zote
zimetajwa. Zinahifadhiwa siku 30, kisha zinafutwa (<i>Options › Schedule › Break recordings</i>: washa au
zima, muda gani, folda nyingine). Rekodi ya kipindi si break na hairekodiwi, wala vitu vya Local.</p>
<p><b>Rekodi za vipindi</b>: vipindi vizima vinarekodiwa vinaporushwa (kipindi cha asubuhi saa 12 hadi saa 3), MP3 moja kwa
kila kipindi pamoja na orodha ya kila wimbo, tangazo na jingle vilivyomo na dakika vilipopigwa: kwa marudio, podcast, au
ushahidi kwa mdhamini. <i>Tools › Program recordings…</i>: iwashe kwenye <b>Shows and settings</b> na uongeze vipindi vya
kituo (jina, muda, siku; kinachoisha baada ya saa sita usiku kinarekodiwa hadi mwisho wake asubuhi). Player ikiwa
imeunganishwa na RadiQ Online, kila kipindi kwenye ratiba yake kinaweza kurekodiwa chenyewe. Viwili vikipishana
(habari ndani ya kipindi cha asubuhi), kirefu ndicho kinarekodiwa. <b>Record</b>: sauti ya player ina muziki, matangazo
na jingle, lakini mtangazaji anayeongea kwenye mic ya mixer hayumo; unganisha program (record) output ya mixer kwenye
line-in ya kompyuta na uchague input hiyo. Isipofunguka, sauti ya player inarekodiwa na dirisha linasema kwa nini.
Zinahifadhiwa siku 14 (unaweza kubadilisha), kwenye folda <i>program recordings</i> ndani ya folda ya data au folda unayochagua (<b>Save in</b> › Choose…); saa moja kwa
128 kbps ni karibu MB 60. <b>Save as</b>: faili moja kwa kipindi kizima (kipindi cha saa 3 ni MP3 moja ya karibu MB 180), au faili kila dakika 15, 30 au 60, zinazoitwa (part 1), (part 2)…, moja baada ya nyingine bila pengo.</p>
<p>Tab ya <b>Schedule</b> inaorodhesha vitakavyopigwa kwanza, cha karibu zaidi juu (vya leo, kisha vya siku zinazofuata);
kisha visivyopigwa tena (siku yao ya mwisho imepita), kisha vilivyozimwa, kwa rangi ya kijivu.</p>
<p>Menyu ya <b>Schedule</b> ina kila kitu kuhusu ratiba: <i>Add to the schedule…</i> (Ctrl+E), <i>Show the schedule</i>,
na kwa kitu kilichochaguliwa kwenye orodha <i>Edit</i>, <i>Enable</i>, <i>Disable</i>, <i>Move</i>,
<i>Run now</i> na <i>Delete</i>; <i>Reminder before scheduled items…</i> inaweka ukumbusho.</p>
<p><i>Add…</i> (kitu cha Local): kwanza <i>Choose files…</i> (kinachukua jina la faili la kwanza; ukipenda
libadilishe). Kisha nyakati na siku zake, kwenye jedwali: mstari kwa kila nusu saa ya siku (<b>Every</b>
inabadilisha kuwa dakika 5, 10, 15, 20 au saa moja, na inakumbukwa kwa wakati ujao) na safu kwa kila siku.
Mwanzoni hakuna alama: bofya kisanduku kuweka au kuondoa alama ya siku hiyo kwa saa hiyo; bofya saa
(pembeni) kuweka alama mstari wake wote, au siku (juu) kuweka siku hiyo kwenye saa zilizokwisha wekewa
alama. Kwa saa iliyo kati ya mistari (mfano 6:05 PM, au hadi sekunde), iweke kwenye <b>Another time</b>
(12 AM ni saa sita usiku, 12 PM ni saa sita mchana) na ubofye <i>Add</i>: inapata mstari wake wa kuwekea
alama. Chini ya jedwali, mstari mmoja unafupisha vilivyowekewa alama. Kisha, ukipenda, <b>From</b> (siku yake ya kwanza) na <b>Until</b> (siku yake ya
mwisho): baada ya siku yake ya mwisho kimeisha muda, kinabaki kwenye orodha kwa rangi hafifu na "(expired)"
na hakipigwi. Orodha inaonyesha saa kwa AM/PM.</p>
<p><i>Run now</i> inapiga kitu papo hapo. <i>Edit…</i> (au kubofya mara mbili juu yake) inabadilisha kitu: jina, muda, siku,
tarehe, faili na jinsi kinavyoanza.</p>
<p><b>Nyakati kadhaa.</b> Kitu kinaweza kupigwa zaidi ya wakati mmoja, kila mmoja kwa siku zake (mfano
habari saa 7:00 AM Jumatatu hadi Ijumaa na 9:00 AM Jumamosi na Jumapili):
ziwekee alama kwenye jedwali. Orodha ya Schedule inaonyesha mstari kwa kila wakati.</p>
<p><b>Vitu vya wakati mmoja</b> vinapigwa kimoja baada ya kingine, kama kundi: safu ya <b>Order</b>
inaonyesha nafasi ya kila kimoja ("1 of 3"). Bofya kulia kimoja › <i>Move</i> › First, Up, Down au Last
kubadilisha mpangilio.</p>
<p><b>Bofya kulia kitu</b> kupata <i>Edit…</i>, <i>Enable</i>, <i>Disable</i> (kinabaki kwenye orodha,
kwa rangi hafifu na "(off)", na hakipigwi), <i>Move</i>, <i>Run now</i> na <i>Delete</i>.</p>
<p><b>Ukumbusho.</b> Sekunde chache kabla kitu hakijaanza, muda unaohesabiwa juu (<i>Next on the schedule</i>)
unakuwa wa buluu na mstari mtulivu kwenye upana wa dirisha unaonyesha kinachokuja, saa ngapi na jinsi gani
("Coming up: ..."). Hakuna tatizo: ni ukumbusho tu. Sekunde
ngapi (10 mwanzoni; 0 inazima): <i>Settings › Options › Schedule</i> (au <i>Schedule › Reminder before scheduled items…</i>). Haitoi sauti (ingeenda
hewani).</p>"""),
    ("mic", "Mic na voice tracks", """
<p><i>Tools › Mic / line input…</i> inachagua chanzo cha sauti (mic au line out ya mixer), gain yake na muziki
ushuke kiasi gani chini yake. Kitufe cha <b>Mic</b> (Ctrl+M) kinaifungua na kuifunga. Sauti inaweza
kusafishwa hapo: <b>bass cut</b> dhidi ya mngurumo na milipuko ya "p", <b>presence</b> kwa sauti iliyo wazi
zaidi, <b>de-esser</b> inayolainisha sauti kali za "s", <b>noise gate</b> inayopunguza kelele za chumba kati ya maneno na <b>compressor</b> inayosawazisha
sauti.</p>
<p>Vyanzo hadi vinne vinaweza kuwekwa hapo (<b>Add…</b>): mic ya mgeni au laini ya simu, kila kimoja na jina
lake, gain na usafishaji wake. Kila kimoja kina kitufe chake karibu na <b>Mic</b>; muziki unashuka kwa kiasi
kikubwa zaidi cha vile vilivyo wazi. Voice tracks zinarekodiwa kutoka cha kwanza.</p>
<p><b>Mic haitoi sauti</b> (mita yake haisogei, rekodi iko kimya): huenda Windows imeizima (mute), kwenye
<i>Settings › System › Sound › Input</i> au kwa kitufe cha mic cha laptop. Windows hapo inatoa ukimya, si
kosa; dirisha la Voice tracks linakwambia linaporekodi kimya.</p>
<p><i>Tools › Voice tracks…</i> (Ctrl+R) inarekodi kiunganishi (link) kutoka kwenye mic na kukiweka baada ya
wimbo: kinaanza juu ya mwisho wa wimbo na wimbo unaofuata unaanza kinapoisha. <b>Listen</b> inapiga rekodi
iliyochaguliwa kwenye headphones, uisikie kabla haijaenda hewani (bonyeza tena kusimamisha). Ukiwa umeweka tiki
<i>Hear the songs on the headphones</i> na kuchagua kwenye foleni wimbo itakaofuata, inapigwa katikati ya nyimbo zake
kama itakavyokuwa hewani: mwisho wa wimbo uliotangulia, sauti yako inapoanza, kisha wimbo unaofuata unapoanza. <b>Edit…</b> inakata
rekodi na kuweka sauti yake; hapo unaweza pia kuondoa kipande katikati (kosa la kutamka) na kuchora fade kwa
mkono kwenye waveform. Ukiweka alama <i>Hear the songs on the headphones</i>, mwisho wa wimbo uliotangulia
unapigwa kwenye headphones zako na kurekodi kunaanza wakati sahihi; <b>Song after ▶</b> inaanzisha wimbo
unaofuata chini ya sauti yako. <b>Delete…</b> (au kitufe cha Delete) inafuta rekodi usiyoihitaji, pamoja na
faili lake; si iliyo kwenye foleni (queue) au hewani (iondoe kwenye foleni kwanza).</p>"""),
    ("plans", "Kurekodi viunganishi mapema", """
<p><i>Tools › Voice tracking ahead…</i> inaandaa saa ijayo: chagua siku na saa kisha bonyeza <b>Make
plan</b> (au panga saa kadhaa kwa mara moja). Nyimbo zinachaguliwa sasa, kama ratiba ya muziki
ingechagua, kila mmoja na saa unaotarajiwa hewani.</p>
<p>Chagua wimbo na urekodi kiunganishi baada yake, kama kwenye <a href="page:mic">Voice tracks</a>; kisha
wimbo unaofuata unachaguliwa, tayari kwa kiunganishi kinachofuata. <b>Another song</b> inachagua wimbo
mwingine, na nyimbo zinaweza kuondolewa au kuhamishwa.</p>
<p>Saa hiyo ikifika (ratiba ya muziki ikiwa imewashwa) redio inapiga mpango huo pamoja na viunganishi
vyako. Muziki ukichelewa kufika saa hiyo, vilivyopangwa kuwa vimeisha vinarukwa.</p>"""),
    ("stream", "Kurusha mtandaoni", """
<p><i>Tools › Streaming…</i> inapeleka redio kwenye seva hadi nne za Icecast au Shoutcast kwa wakati mmoja,
kila moja kwa bitrate yake, kama MP3 (au Ogg Vorbis kwa Icecast) pamoja na majina ya nyimbo. Kwa seva ya
Shoutcast 2 yenye stream kadhaa, weka <b>Stream ID</b>. Kila moja inaunganika tena yenyewe;
mstari wa chini unaonyesha ● Streaming au ● Stream down.</p>"""),
    ("silence", "Kengele ya ukimya", """
<p><i>Tools › Silence alarm…</i> inaangalia ukimya hewani wakati redio inapiga (sekunde 10 chini ya -50 dBFS
kwa kawaida). Inaweza kuruka wimbo ulio kimya, kupiga faili, playlist au folda ya akiba kukiwa hakuna
kingine, na kuita webhook (kwa mfano kutuma ujumbe wa Telegram) ukimya unapoanza na unapoisha.</p>
<p>Ukiwa na <i>Start and stop the music on its own</i> (Music scheduling), hakuna kinachopigwa hewani saa za ratiba zikisimamisha
muziki, kwa hiyo kengele inalia pia (taarifa tu: hakuna kinachorukwa wala kupigwa); ondoa tiki <b>Also when the music clocks
stop the music</b> kama kuna kitu kingine hewani saa hizo.</p>
<p><b>Listen to the stream</b>: weka anwani ya stream ya redio hapo (<i>Use my stream</i> inajaza ile ambayo player hii
inaituma) na player itaisikiliza kama msikilizaji. Kama
wasikilizaji wanasikia ukimya, au stream imezimika, wakati inapiga, dirisha linaonyesha <b>STREAM SILENT</b> na
taarifa zinatumwa.</p>
<p>Kichupo cha <b>E-mail</b> kinatuma taarifa kwa barua pepe: chagua <b>Provider</b> (Gmail, Outlook, Microsoft 365,
Yahoo) na server inajazwa; kwa Gmail nenosiri ni app password kutoka Google Account › Security › App passwords. Kichupo cha <b>SMS</b> kinazituma kwa SMS: chagua <b>Service</b>
(Africa's Talking, Beem Africa, NextSMS, Twilio, Infobip, au <i>Other</i>: huduma yoyote inayotuma kwa anwani ya wavuti,
yenye {to} na {message} ndani yake) na ujaze inachoomba (akaunti yenye salio). Simu ya studio ikishaunganishwa
(Tools › OnAir Phone), <i>OnAir Phone (the studio phone)</i> inaonekana pia: simu inatuma taarifa kwa laini yake
kupitia RadiQ Online, hivyo hakuna akaunti ya SMS inayohitajika, ni salio la simu tu; inaulizwa <b>Send to</b> pekee.
Namba ziwe na msimbo wa nchi: +255712345678. Mstari ulio kando ya <b>Send a test alert</b> unasema nani
anaambiwa (kitufe kinabonyezeka akiwepo mtu); kinahifadhi na kuzijaribu zote.</p>"""),
    ("options", "Mipangilio", """
<p><i>Settings › Options…</i> (Ctrl+,) ina:</p>
<ul>
<li><b>General</b>: kuanza na Windows, kuendelea kupiga baada ya kuwashwa upya, picha ya mwanzo, kuzima engine pamoja na dirisha,
kuuliza kabla ya kufunga, <i>Ask first</i> (swali la Ndiyo/Hapana kabla ya Stop, kufuta foleni au kufuta tukio; imezimwa mwanzoni), na kuangalia toleo jipya mara moja kwa siku (linaonyeshwa chini kulia; pia
<i>Help › Check for updates…</i>, na huwashwa au kuzimwa kwa <i>Help › Check for updates automatically</i>).
Toleo jipya linaonyeshwa pia juu kulia kwenye menyu. Kwenye Windows, <b>Update to …</b> kisha <b>Download and
install</b> inalipakua ndani ya player na kulihakiki dhidi ya faili lililochapishwa; <b>Install now</b> inafunga player
kwa karibu nusu dakika, inaweka toleo jipya mahali pa la zamani na kuifungua tena, ikiendelea kupiga. Mipangilio,
ratiba na muziki havibadilishwi; usakinishaji ukishindikana, toleo la zamani linabaki. <b>Install later</b>
inahifadhi upakuaji kwa kitufe cha juu kulia.</li>
<li><b>Appearance</b>: giza, mwanga, au kama Windows.</li>
<li><b>Schedule</b>: ukumbusho kabla ya kitu cha ratiba, maandishi yanayoonyeshwa kwenye skrini, ukaguzi kabla ya break, rekodi za break.</li>
<li><b>Backup</b>: nakala ya kilichopo kwenye PC hii pekee (mipangilio, ratiba, play log, nakala ya RadiQ Online na
uthibitisho wa kupigwa unaosubiri), inatengenezwa kila siku yenyewe na kwa <i>Back up now</i>. Chagua folda kwenye
diski nyingine au USB. <i>Restore…</i> inarudisha nakala: engine inaanza upya kutoka kwake, na nakala ya hali ya sasa
inatengenezwa kwanza, ili iweze kurudishwa.</li>
<li><b>RadiQ Online</b>: uunganisho wa moja kwa moja (tazama <a href="page:online">RadiQ Online</a>), na kituo kama
RadiQ Online inavyokijua (jina, kauli mbiu, mawasiliano, nembo).</li>
<li><b>RadiQ Bridge</b> (moja kwa moja: <i>Settings › RadiQ Bridge…</i>, Ctrl+Shift+B): cha kuweka kwenye mipangilio ya player ya RadiQ Bridge (chagua RadiQ Player; IP
address, kwa <i>Copy</i>, port na password), kama RadiQ Bridge imeunganishwa na mara ya mwisho ilipowasiliana
(au ilikataliwa: password si sahihi). Password si lazima kwenye kompyuta ya peke yake na inaanza kazi papo hapo;
<i>Allow other PCs on the network</i> inaruhusu RadiQ Bridge kwenye kompyuta nyingine kuunganisha, kwa anwani
ya kompyuta hii inayoonyeshwa hapo (weka password basi). Port mpya au alama hiyo inawasha engine upya (sekunde
chache za ukimya).</li>
<li><b>Output</b>: kadi ya sauti, kuchelewa kwake, crossfade, na <b>headphones</b> za kusikiliza nyimbo
unapoandaa (hazifiki hewani kamwe). Kadi mpya au kuchelewa kunatumika engine ikiwashwa upya:
baada ya kuhifadhi inauliza kuiwasha upya sasa (sekunde chache za ukimya; inaendelea kucheza), au baadaye kwa
<i>File › Restart the engine</i>.</li>
<li><b>Files</b>: kuondoa ukimya, ukubwa wa sauti (loudness), limiter, on-air processor na alama za mix za moja kwa moja.</li>
</ul>"""),
    ("online", "RadiQ Online", """
<p>Kituo kinachotumia RadiQ Player hakihitaji RadiQ Bridge: player inaunganishwa yenyewe na akaunti ya kituo ya
RadiQ Online. Katika <i>Settings › Options › RadiQ Online</i> (moja kwa moja: <i>Settings › RadiQ Online…</i>,
Ctrl+Shift+O, au bonyeza <b>RadiQ Online</b> chini ya dirisha) weka alama kwenye <b>Link this player to RadiQ
Online</b>, andika <b>account id</b> na <b>API key</b> ya kituo (zile zinazotumiwa na RadiQ Bridge), bonyeza
<b>Test the connection</b>, kisha <b>Save</b>.</p>
<p><b>Bado huna akaunti ya RadiQ Online?</b> Player ni bure; RadiQ Online (wateja, booking, ankara na proof of play)
ni usajili wa kulipia. <i>Settings › Join RadiQ Online…</i> (au <b>Join RadiQ Online…</b> kwenye ukurasa wa Options)
inaonyesha mipango na bei zake kwa nchi yako, na muda wa majaribio bure ukiwepo. Chagua mpango, jaza taarifa za kituo
(jina, mahali, barua pepe na simu yako; kwenye maelezo masafa yake au link ya stream) kisha bonyeza <b>Send the
request</b>. Hakuna kujisajili hapa: timu ya RadiQ inakagua kila kituo, mara nyingi kwa kukisikiliza hewani, na
inawasiliana nawe. Kisha dirisha linaonyesha ombi lilipofikia (<b>Sent</b>, <b>In touch</b>, <b>Approved</b>),
likiulizwa upya kila linapofunguliwa; likikubaliwa, timu ya RadiQ inakupa account id na API key za ukurasa huu.</p>
<p>Unahamia kutoka RadiQ Bridge au app ya zamani ya RadiQ kwenye PC hii? Bonyeza <b>Import from an earlier RadiQ…</b>
kwenye ukurasa huo huo na uchague folda yake (yenye Radiq.exe, mfano C:\\radiq_app). Player inaonyesha ilichokipata
(kituo, akaunti yake ya RadiQ Online, idadi ya faili za matangazo), kisha inachukua muunganisho wake (unajaribiwa
kwanza: hakuna kinachohifadhiwa usipounganika) na kunakili faili za matangazo ilizopakua, hivyo hakuna cha kuandika
wala kupakua upya. Breaks, vipindi na wateja vinakuja kutoka RadiQ Online kwenye sync ya kwanza. Folda ya RadiQ ya
zamani inasomwa tu: ifunge baadaye (au zima sync yake ya RadiQ Online), la sivyo zote mbili zitarusha breaks zile
zile.</p>
<p>Mara ya kwanza player inapounganishwa na akaunti, dirisha la <b>Connected to RadiQ Online</b> linaonyesha jina na
nembo ya kituo (si kituo chako? hakiki account id) na kufuatilia sync ya kwanza hatua kwa hatua: wasifu wa kituo,
sauti za matangazo zikipakuliwa, vipindi vya matangazo vya leo na kesho na kinachofuata, na ratiba ya vipindi.
Linasema kama player inapiga (matangazo yanarushwa tu ikipiga, pamoja na kitufe cha <b>Play</b>) na kama matangazo
yanaanza kwa wakati kamili, na kukupeleka kwenye <b>Ads today</b>, <b>Schedule</b>, <b>Programs timetable</b> au
kuunganisha <b>OnAir Phone</b>. Linaonekana mara moja kwa kila akaunti.</p>
<ul>
<li>Kila baada ya dakika chache (<i>Sync every</i>) inasawazisha kwa mpangilio wa RadiQ Bridge: wasifu wa kituo,
<b>wateja</b> (clients), <b>matangazo</b> (kila moja la mteja wake) na ratiba ya wiki ya vipindi vya matangazo
(<b>events</b>), kisha ratiba ya vipindi. <b>Ads today</b> inataja mteja wa kila tangazo.
<b>Delete ad files no longer used</b> (imewashwa isipozimwa) inafuta faili la zamani la tangazo RadiQ Online
ikishalipa jipya, na faili za matangazo yaliyoondolewa huko: baada ya sync, siku moja baada ya kutotumiwa na chochote
(tangazo, kipindi cha matangazo, foleni au script). Rekodi za vipindi na za simu haziguswi kamwe. Inapakua faili za matangazo na kuhakikisha kila moja inapigika. Faili isiyopigika inaachwa nje ya kipindi chake na
kutajwa kwenye ukurasa.</li>
<li>Vipindi vya matangazo vya leo na kesho vinaingia kwenye <a href="page:events">ratiba (Schedule)</a> (yametengenezwa na
RadiQ Online: yabadilishe ndani ya RadiQ Online, sync inayofuata italeta mabadiliko). Kipindi kilichorekodiwa
kinapigwa kutoka kwenye rekodi yake kwenye PC hii kwa muda wake. Player inauliza kila dakika 5 (au bonyeza
<b>Sync now</b>): break au kipindi kilichopangwa muda mfupi kabla ya muda wake, kikifika hadi dakika 5 baada ya muda
wake, bado kinapigwa mara moja (log inasema "it plays now"); baada ya hapo kinahesabiwa kimekosa (Ads today).</li>
<li>Kila kitu kinahifadhiwa kwenye PC hii: matangazo yanapigwa hata intaneti ikikatika, na uthibitisho wa
kupigwa (kila tangazo, lilipoanza hasa) unasubiri hapa hadi RadiQ Online irudi.</li>
<li><i>Tools › RadiQ Online ads…</i> inaonyesha kila tangazo ambalo RadiQ Online inalo kwa kituo, kama dirisha la Ads
la RadiQ Bridge: mteja wake, urefu, kama liko kwenye PC hii (<b>✓ Downloaded</b>; <b>Not booked</b>: tangazo ambalo
halijapangwa wiki hii halipakuliwi mpaka lipangwe; <b>⚠ Not downloaded</b> na sababu), mara ngapi limepangwa wiki hii na
litapigwa lini tena. Tafuta, aina, <b>Not ready</b>; maelezo ya lililochaguliwa, <b>Listen</b> kwenye headphones (kamwe
si hewani), <b>View script</b> kwa tangazo la kusoma, na <b>Sync now</b>.</li>
<li>Upau wa chini unafuatilia kila sync inavyoendelea (<b>⟳ Syncing RadiQ Online: downloading ads 3 of 7</b>), kisha
unasema mara ya mwisho ilipo-sync na break ngapi mpya imeleta (<b>● RadiQ Online · synced 15:41 · 1 new</b>; mpya
zimetajwa kwenye maelezo yake). Ubofye kupata matangazo, Ads today, Sync now na ukurasa wake wa Options.</li>
<li>Taa iliyo chini ya dirisha: <b>● RadiQ Online</b> kijani imeunganishwa, <b>⚠</b> njano kuna tatizo (matangazo
yaliyopo tayari bado yanapigwa). Bonyeza ili kufungua ukurasa.</li>
<li><b>Mention</b> (maandishi yanayosomwa na mtangazaji) inafunguka kwenye skrini nzima kwa muda wake, kila moja
kwenye tab yake, ukiweka alama kwenye <i>Options › Schedule › Scripts › Show scripts to read on air</i> (imezimwa
isipowashwa). Inaripotiwa kwa RadiQ Online kuwa imesomwa hewani pale tu mtangazaji anapobonyeza <b>Done
reading</b> (kuifunga kwa ✕ hakuhesabiwi); isiyosomwa inaonekana <b>Missed</b> kwenye Ads today. Kwa hiyo kwa
mentions, washa scripts. Pia hapo, kila kimoja
kimezimwa kisipowashwa: muziki kushushwa wakati inaonyeshwa (kiasi gani; dB 60: kimya) na kurudi kwenye Done
reading, na kufungua mic 1 wakati inaonyeshwa. Vitufe vya jingle na mic havishushwi.</li>
<li><b>Ratiba ya vipindi</b> inakuja pia (<i>Tools › Programs timetable</i>: wiki nzima, siku kwa upana na safu kwa kila muda, kila kipindi na
watangazaji wake, safu ya leo imewekwa alama na kipindi kilicho hewani sasa kwa kijani):
uthibitisho wa kupigwa wa kila tangazo unataja kipindi lilichopigwa ndani yake. Vipindi vinatengenezwa ndani ya RadiQ
Online.</li>
<li>Ikiwa imeunganishwa, matukio ya RadiQ Bridge ndani ya player hii yanazimwa, la sivyo kila tangazo
lingepigwa mara mbili; zima uunganisho wa RadiQ Bridge na player hii.</li>
</ul>
<p><b>Ads today</b> (kichupo kwenye safu ya kulia) inaonyesha matangazo ya leo: kila moja lililopigwa au
mention iliyosomwa, na break yake, na kama RadiQ Online imepata uthibitisho wake (<b>✓ Sent</b>, <b>Waiting</b>
mtandao ukiwa haupo, au <b>Refused</b>); tangazo ambalo break yake imepita zaidi ya dakika 5 bila kupigwa
linaonyeshwa <b>Missed</b> kwa rangi nyekundu. Kichupo hiki kinakuwa
kijivu hadi RadiQ Online iunganishwe na player hii: ukikibofya kinaeleza hivyo, na <i>Link RadiQ Online…</i>.</p>
<p>Tangazo lililokosa bado linaweza kupigwa leo, kwa mkono: lichague (Ctrl au Shift kwa zaidi ya moja, au bofya
kulia › <i>Choose all missed</i>) na ubonyeze <b>Play next</b> (baada ya kinachopigwa sasa) au <b>Play now</b>
(kinachopigwa kinafifishwa, kama kwa break). Linaonyeshwa <b>To play late</b> hadi lipigwe, kisha <b>Played
late</b>, na RadiQ Online inalipata kama limepigwa, na muda wa break yake na muda lilipopigwa kweli. Mention
iliyokosa inafunguka tena; inahesabiwa mtangazaji akibonyeza Done reading.</p>
<p>Matangazo yakikosa, mstari kwenye dirisha kuu unaeleza hivyo (mangapi, break zipi), na <b>Show them</b> (Ads
today, yaliyokosa yamechaguliwa) na <b>Play them next</b> (yote, baada ya kinachopigwa sasa). ✕ inauficha hadi
matangazo mengine yakose. Umezimwa mwanzoni: uwashe kwenye
<i>Options › RadiQ Online › Missed ads</i>; na unaonekana tu RadiQ Online ikiwa imeunganishwa na player hii. Yaliyokosa yanajulikana mara
baada ya kuwasha upya, hata bila mtandao: break za wiki zinahifadhiwa kwenye kompyuta hii.</p>"""),
    ("phone", "OnAir Phone", """
<p>RadiQ OnAir ni app ya simu ya studio: SMS na simu za wasikilizaji zinaenda kutoka kwenye simu hadi RadiQ Online,
na RadiQ Player inazionyesha (<a href="page:online">RadiQ Online</a> ikiwa imeunganishwa).
Fungua <i>Tools › OnAir Phone…</i>.</p>
<ul>
<li><b>Phones</b> (kichupo cha kwanza: unganisha simu kwanza): <b>Pair a phone…</b> kwanza inafungua masharti ya
OnAir Phone (kinachokusanywa, na wajibu wa kituo kama kuwaambia wanaopiga kuhusu kurekodiwa): mara ya kwanza, na tena
yakibadilika, mtu mwenye dhamana ya kituo anaandika jina na cheo chake, anaweka alama kwamba anayakubali kwa niaba ya
kituo, na kubonyeza <b>Accept</b>. Kisha QR code inaonekana; iscan kwa RadiQ OnAir kwenye simu. <b>Terms and
privacy ›</b> inayafungua ili kuyasoma wakati wowote. <b>Unpair</b> simu iliyopotea au iliyobadilishwa.</li>
<li><b>Messages and calls</b>: SMS na simu za siku iliyopita, mpya juu kabisa, zinasasishwa zenyewe. Simu yenye
rekodi: ichague, kisha <b>Put the recording next in the queue</b> ili kuipiga hewani.</li>
<li><b>Client SMS</b>: RadiQ Online inaweza kumtumia kila mteja SMS kutoka kwenye simu dakika chache kabla ya tangazo
lake. Weka dakika na maneno hapa; SMS za leo na jinsi kila moja ilivyokwenda zinaorodheshwa. Player inaiambia RadiQ
Online wakati kila kipindi cha matangazo kinatarajiwa hasa, ili SMS iende kwa wakati hata kipindi kikisogea.</li>
<li>Chini ya dirisha: taa ya simu (kijani iko hewani, njano kuna tatizo kama betri ndogo, nyekundu kimya),
<b>Messages</b> pamoja na idadi ya mpya, mstari wakati simu ya msikilizaji inaita (pamoja na simu zake za wiki hii), na
kila SMS mpya kwa dakika moja.</li>
</ul>
<p><b>Messages</b> (<i>Tools › Messages…</i>, Ctrl+Shift+M, au bonyeza mstari wa SMS mpya): dirisha la kusoma SMS na
simu za wasikilizaji hewani. Kila moja ni kadi yenye herufi za mwanzo za jina la msikilizaji, jina au namba, ilipofika
na kipindi chake; mpya juu kabisa, mpya zimezungushiwa mstari hadi uzibonyeze, <b>Mark all as read</b> au dirisha
lifungwe. Onyesha All, SMS au Calls, kipindi kimoja (SMS inayoanza na msimbo wa kipindi, mfano "KBS salamu…", ni ya
kipindi hicho; nyingine ni za kipindi kilichokuwa hewani ilipofika), au tafuta jina, namba au maneno. <b>A+</b> na
<b>A−</b> zinakuza au kupunguza maandishi ili kusoma ukiwa kwenye mic (yanabaki hivyo). Liache wazi pembeni ya player au
kwenye skrini ya pili: ujumbe mpya unafika ndani ya sekunde chache.</p>"""),
    ("radiq", "Pamoja na RadiQ Bridge", """
<p>RadiQ Bridge inaiongoza RadiQ Player kama RadioBOSS, mAirList, ZaraRadio, Jazler na PlayIt Live: chagua
RadiQ Player katika <i>Settings › Options › Radio player</i> ya RadiQ. RadiQ inaongeza kila kipindi cha
matangazo na kila kipindi kama kitu cha <a href="page:events">ratiba (Schedule)</a> na inathibitisha vilivyopigwa kutoka
kwenye play log ya RadiQ Player.</p>"""),
    ("trouble", "Kitu kikienda vibaya", """
<ul>
<li><b>ENGINE OFFLINE</b>: engine haifanyi kazi. Funga na ufungue dirisha; linaiwasha engine.</li>
<li><b>Output lost</b>: kadi ya sauti haipo. Engine inaisubiri na inaweka ratiba kwa wakati.</li>
<li><b>DEAD AIR</b>: ona <a href="page:silence">kengele ya ukimya</a>.</li>
<li>Kuitumia RadiQ kilichotokea: <i>Help › Report a problem…</i> inahifadhi kumbukumbu (log) ya engine kwenye
faili moja.</li>
</ul>"""),
]

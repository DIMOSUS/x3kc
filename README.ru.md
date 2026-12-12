# x3kc

Декомпилятор и компилятор **скриптов KC** игр *X3: Terran Conflict* и *X3: Albion Prelude* — игровой логики в
`L/x3story.obj`, `x3galedit.obj`, `x3intro.obj` и `x3config.obj` — с именами и комментариями для классов, полей и
функций, а также декодер и сборщик обычных **MSCI**-скриптов.

[English version](README.md)

- **Точно.** Объект → Си-подобный исходник → объект даёт тот же файл байт в байт для каждого объекта каждой
  версии TC и AP (проверено 99 объектов). Все методы выходят исходником, ассемблерные вставки не нужны.
- **С именами.** В объектах нет имён, кроме имён методов. x3kc содержит имена и комментарии для AP 3.3: все 280
  классов x3story, 1 724 поля, ~6 500 описанных методов, ~6 700 комментариев. Они хранятся в переносимом виде и
  применяются и к другим сборкам — там, где код совпадает.
- **Для модов.** `compile --base` сохраняет загрузку сейвов исходного объекта (и прошлых версий вашего мода):
  новый build, метки добавленных полей, карты адресов для загрузчика сейвов и отказ, если правка сломает сейвы.
- **MSCI.** `msci dis` печатает скрипт так, как его показывает игровой редактор (99,6 % строк совпадают с
  текстом самой игры), `msci asm` собирает отредактированный текст обратно в XML скрипта, `msci new` — новый
  скрипт по одному тексту; `dis` → `new` воспроизводит код каждого скрипта игры (AP 697 из 697, FL 1 020 из
  1 020), так что скрипты можно хранить текстом. AP и Farnham's Legacy (`--addon addon2`). [Руководство по написанию
  скриптов](docs/ru/msci_manual.md) и справочник команд, сгенерированный из базы игры ([AP](docs/msci_commands_ap.md),
  [FL](docs/msci_commands_fl.md)). `msci build` добавляет слой исходника поверх (`.xms`, [MSCI
  sugar](docs/ru/msci_manual.md#msci-sugar-xms)): препроцессор (`#define`, `#ifdef`,
  `#include`), функции с собственными переменными, блоки `sub`, `foreach`, `+=` / `++` и предупреждения о типах;
  всё опускается до обычного текста редактора, так что результат выполняет игра без правок, а текст игры
  собирается без изменений.
- **Mission Director.** `md dis` превращает director-XML в компактный C-подобный текст (`.xmd`: `cue X {
  condition {...} action { if (...) {...} else {...} } }`, `N = V;`, `$var`, `@param`), `md asm` собирает обратно;
  байт в байт для каждого штатного файла (AP 88/88, FL 85/85), символов примерно в 1,5 раза меньше; неизвестные
  элементы и атрибуты, скобки и ссылки на cue проверяются с file:line. [docs/ru/md.md](docs/ru/md.md).
- **Проверено до игры.** Каждая сборка проходит верификатор байткода, а эмулятор скриптовой VM игры исполняет
  код самого объекта — нативы как в exe, MSCI-скрипты через интерпретатор игры, перенос сейвов на новую
  сборку, — так что мод можно проверить, не запуская игру.
- **На экране.** Как скрипты рисуют HUD и как мод добавляет свой элемент: [docs/ru/screen.md](docs/ru/screen.md),
  с рабочим счётчиком FPS — примером ниже.

Нужна только стандартная библиотека Python (3.8+).

## Установка
```
pip install .            # или без установки: python -m x3kc ...
```

## Быстрый старт
```
x3kc extract "C:/Games/X3 Terran Conflict" objs              объекты, которые загружает игра
x3kc decompile objs/x3story.obj src --names auto             src/x3story.kc (+ .pool, .ptch)
x3kc compile src/x3story.kc -o check.obj --check objs/x3story.obj   до правок: «identical»
# правим src/x3story.kc
x3kc compile src/x3story.kc -o x3story.obj --base objs/x3story.obj  мод, с которым грузятся старые сейвы
x3kc smoke objs/x3story.obj x3story.obj                      прогнать все методы обеих сборок, сравнить
x3kc cat mod/08.cat --pack L/x3story.obj=x3story.obj         упаковать в каталог
```
Исходник держите в git? `decompile --no-offsets` не пишет адрес метода (`// 131f2b`) после строки `function`:
иначе любая вставка кода сдвигает адреса всех следующих методов и раздувает diff. `compile` всё равно.
`decompile new.obj src --names auto --no-offsets --names-from old.obj` к тому же сохраняет идентификаторы, с
которыми декомпилируется предыдущая сборка, — и настоящие имена, и номерные (`v12`, `m5`, `g7`) — у локальных
переменных, полей и глобалов, чей код по-прежнему совпадает (методы по имени, инструкции по порядку; поля и глобалы
по типу и начальному значению); новые получают новые номера, выше номеров предыдущей сборки. Без этого одна
вставленная локальная переменная или глобал перенумеровывает всё после себя (патч сообщества Farnham's Legacy:
131 000 строк diff в x3story с перенумерацией, 22 000 без неё).

**Проект из многих файлов.** x3story.kc — это 8–12 МБ в одном файле. `decompile … --split` (сочетается с
`--names`, `--no-offsets`, `--names-from`) пишет вместо него каталог: `x3story.kcs` — индекс, перечисляющий части в
порядке исходника (порядок задаёт только он), `@header.kc` (директивы и глобальные переменные), по файлу
`<Class>.kc` на класс (`C2259.kc` у безымянного) и `@<Function>.kc` на глобальную функцию; `.pool` и `.ptch` не
меняются. `x3kc split src/x3story.kc src/x3story` и `x3kc join src/x3story src/x3story.kc` переводят готовый проект
туда и обратно как текст — с вашими комментариями и форматированием, `join(split(x))` равен `x` байт в байт.
`compile`, `savecheck` и `msci map` принимают каталог (или его `.kcs`) везде, где принимают `.kc`, а ошибки
называют часть: `Client.kc:123:`. Один проект на каталог. Имя файла части лишь помогает найти класс: если оно без
учёта регистра совпадает с более ранним (или с именем устройства Windows вроде `Con`), файл называется
`Name~<id класса>.kc`; переименованный класс работает и со старым именем файла, следующий `split` переименует файл.
Новый класс или глобальная функция: `x3kc add src/x3story class Radar --parent ScriptObject` (или `function
DrawRadar`) пишет `Radar.kc` по шаблону и вносит его в индекс — после последней части-класса (функции) или
`--after <часть>`; без `--id` класс получает следующий номер выше всех номеров проекта, не меньше 9500 (стоковые
объекты используют 50..9003); существующее имя или номер отвергаются. `x3kc remove src/x3story Radar` убирает часть.
`compile` отказывается, если в папке проекта лежит `.kc`, которого нет в индексе (он молча не собрался бы), и если
файла из строки индекса нет.

**Пересборки.** `compile --cache DIR` хранит в DIR, вне исходников, то, что между сборками не меняется: разобранные
тела функций (правка переразбирает только затронутые тела; новый или переименованный класс, поле, метод или
глобал — все) и то, что `--base` выводит из базового объекта. Объект байт в байт тот же, что без кэша
(`--no-cache`); отсутствующий или устаревший кэш стоит только времени; у каждого набора значений `-D` своя запись. AP x3story с `--base`: 7,5 с без кэша,
6,0 с с ним (до того, как `--base` перестал выравнивать неизменённые методы через difflib, было 108 с).

**Цели.** `compile`, `verify`, `savecheck` и `natives` принимают `--target` — exe, для которого объект: `ap`
(X3AP.exe, по умолчанию), `fl` (X3FL.exe), `x3_src-ap` / `x3_src-fl` (движок x3_src, переписанный exe, собранный как
AP / FL: нативы редакции плюс его собственные). От цели зависит, какие нативы есть — вызов другого отвечает 0, о нём
предупреждение: `native X exists only in the x3_src engine (the original exe answers 0)`, `... only in Farnham's
Legacy (the AP exe answers 0)`, `... only in Albion Prelude (the FL exe answers 0)`, иначе `native X is unknown to
X3AP.exe`, — и какие нативы всегда отвечают сразу (их вызовы не адреса возврата в сейве для `--base`). Списки:
`x3kc/natives_ap.txt` и `natives_fl.txt` (имена нативов среди строк каждого exe, `docs/natives/native_strings.py`; FL
добавляет `B3D_InstGetQualityModifier` и `B3D_InstSetQualityModifierRecursive` и не имеет `X2_GetModName`),
`natives_x3src.txt` (собственные нативы движка), `sync_natives_ap.txt`, `_fl.txt`, `_x3src.txt` (шаг 5 `--base` в
[docs/ru/kc.md](docs/ru/kc.md)). Языковой сервер берёт цель из переменной окружения `KCLSP_KC_TARGET`, иначе из файла
`.x3kc-target` (одно слово) в папке проекта или выше, иначе `fl` для пути с папкой `fl` или `addon2`, иначе `ap`.
`x3kc natives [--target T] [имя или префикс]` печатает нативы цели по строке: имя, группа, аргументы -> результат,
сразу / может ждать, в каких exe есть (AP+FL, AP only, FL only, x3_src only) и краткое описание (summary) из
`docs/natives/spec_<GROUP>.jsonl`; `--full` печатает все поля записи.

**Справочник нативов.** [docs/natives/README.md](docs/natives/README.md) описывает каждый натив X3AP.exe, X3FL.exe и
движка x3_src (998 записей, страница на группу: SA, SE, TI, B3D, J3D, INS, X2, STA, P, MOV, SFX, GS): формы вызова,
результат, ждёт ли задача (точки возврата сейвов), полное поведение, отличия FL и x3_src, ошибки оригинала и
уверенность каждой записи. Справочник на английском и генерируется из spec-файлов (`x3kc natives-ref`; `--check`
сверяет их со списками нативов). Где вердикт `waits` расходится со списками «сразу»:
[docs/natives/sync_review.md](docs/natives/sync_review.md).

MSCI:
```
x3kc msci-setup "C:/Games/X3 Terran Conflict" work           тексты, имена товаров, база команд, скрипты
x3kc msci dis work/msci_db.json work/scripts/plugin.foo.xml > foo.txt
# правим foo.txt
x3kc msci asm work/msci_db.json work/scripts/plugin.foo.xml foo.txt > plugin.foo.xml
x3kc msci new work/msci_db.json my.script.txt -o my.script.xml       новый скрипт: шапка из строк `//`
x3kc msci build work/msci_db.json my.script.xms -o my.script.xml     то же из MSCI sugar (--text: опущенный текст)
```
Farnham's Legacy: `x3kc msci-setup "<папка TC>" work-fl --addon addon2` (и `extract … --addon addon2`).

**Установка движка x3_src.** Движок x3_src (x3rw) читает поверх игры папку мода: `<игра>/addon_mod` (FL
`addon2_mod`), её каталоги `01.cat`, `02.cat`, ... (до первого пропущенного номера) — выше всех каталогов игры,
её россыпь (разложенная как папка игры) — выше них. `extract`, `msci-setup`, `texts` и `wares` тоже читают её,
если она есть, так что объекты, база команд (собственные команды движка, в FL среди них 3400-3408), тексты,
имена товаров и скрипты — те, что грузит движок; первая строка вывода называет папку. `--mod DIR` — другая папка
(`-mod DIR` движка), `--no-mod` — одна игра, как её видит стоковый exe. Функции Python (`gameio.extract`,
`gameio.msci_setup`) читают одну игру, если не передан `mod=`.

Mission Director:
```
x3kc md dis "addon/director/2.183 Dual Convoy.xml" -o dc.xmd     XML -> текст
# правим dc.xmd
x3kc md asm dc.xmd -o "2.183 Dual Convoy.xml"                    текст -> XML
x3kc md check addon/director                                     круг для всей папки: N/N identical
```

`x3kc help` — список всех команд.

## Пример: счётчик FPS
Мод, написанный по декомпилированному `x3story.kc`: кадры в секунду в правом верхнем углу экрана. Кадры считаются
в покадровом обработчике `Client.Vbi`, число печатается в полосу текстуры тултипа, которую показывает только квад
счётчика. Подключается двумя строками:

```c
class Client = 150 {
    function Vbi() {
        FpsCounter.Vbi();
        ...
    }
    function Restart(arg1) {
        FpsCounter.Reset();
        ...
    }
}
```

и сам класс:

```c
class FpsCounter = 9500 {
    var scene = 0;  // B3D scene of the counter, 0 until created
    var camera = 0;  // camera of that scene
    var inst = 0;  // tooltip body instance
    var frames = 0;  // frames counted since startTime
    var startTime = 0;  // real time (ms) the count started

    function Vbi() {
        var now = TI_GetRealTime();
        if (!scene) {
            Create();
            frames = 0;
            startTime = now;
            return;
        }
        frames += 1;
        var elapsed = TI_CmpTime(now, startTime);
        if (elapsed >= 1000) {
            Draw(frames * 1000 / elapsed);
            frames = 0;
            startTime = now;
        }
    }

    function Create() {
        scene = B3D_SceneAlloc();
        if (!scene) {
            return;
        }
        B3D_SceneSetName(scene, "FPS scene");
        camera = B3D_CameraAlloc();
        if (camera) {
            B3D_CameraAddToScene(camera, scene);
            B3D_InstSetPos(camera, 0, 0, 0);
            B3D_InstSetRot(camera, 0, 0, 0);
            B3D_InstSetName(camera, "FPS camera");
            B3D_CameraSetViewPort(camera, 0, 65536, 0, 65536);
            B3D_CameraSetFlags(camera, 0);
            // above the HUD overlay (61), subtitles (140) and game tips (150)
            B3D_CameraSetPri(camera, 155);
        }
        inst = B3D_InstAlloc();
        if (inst) {
            B3D_InstSetBody(inst, B3D_GetBodyID("effects/menugfx/GUI/tooltip"));
            B3D_InstAddToScene(inst, scene);
            B3D_InstSetRot(inst, 0, 0, 0);
            // 0x200 pixel-space 2D, 0x1000 | 0x4000 position = centre of the quad from the top left corner
            B3D_InstSetFlags2(inst, B3D_InstGetFlags2(inst) | 0x5200);
            B3D_InstSetInvis(inst, 0);
        }
        B3D_SceneEnable(scene);
    }

    function Draw(fps) {
        var text = SE_SPrintf("%d FPS", fps);
        B3D_TexRectFill(1230, 0, 232, 256, 24, 0);
        B3D_TexTextBlock(1230, text, gHudFont, 256 - 6 - B3D_TexTextWidth(text, gHudFont, 129), 236, 0, 0xFFD2D2D2, 129);
        // centre 128 - 232 from the top: texture rows 232..255 are screen rows 0..23, the rest is above the screen;
        // set every second, as the screen width may not be known yet when the scene is made in the first frame
        if (inst) {
            B3D_InstSetPos(inst, B3D_ScreenGetWidth() - 128, -104, 0);
        }
    }

    // The handles of a saved game are stale after a load: forget them (never free them, they may belong to others now).
    function Reset() {
        scene = 0;
        camera = 0;
        inst = 0;
    }
}
```

Сборка — `x3kc compile src/x3story.kc -o x3story.obj --base objs/x3story.obj`, упаковка в `addon/05.cat`; стоковые
сейвы продолжают загружаться. Зачем каждая строка — сцены, тела, рисуемые текстуры, пиксельные координаты, что не
работает — в [docs/ru/screen.md](docs/ru/screen.md).

## foreach, подсказки типов, условная компиляция
Сахар только для компилятора, для кода, написанного руками; в объект попадает лишь обычный код, который он
обозначает, декомпилятор его не пишет (правила — в [docs/ru/kc.md](docs/ru/kc.md)):
```
for (var x in ships) { … }                    for (var i, x in ships) { … }      массив: элемент / индекс, элемент
for (var k, v in table t) { … }               for (var k in table t) { … }       таблица: ключ, значение / ключ
var s: Ship = gPlayerShip;   function Attack(enemy: Ship, n): Ship { … }    подсказки: предупреждения о вызовах
#ifdef DEBUG … #elif LEVEL > 1 … #else … #endif                                     условные строки
x3kc compile src -o out.obj -D DEBUG -D LEVEL=2 -D MODE=fast                        имена для #if / #ifdef
```
foreach идёт по снимку массива (ключей таблицы), сделанному в начале, так что удалять элементы в теле безопасно, а
удалённые всё равно обходятся. Он разворачивается в цикл `for` по скрытым локальным (контейнер, размер, индекс):
кадр больше, и `--base`
отказывает в методе, где задача может ждать (примечание называет foreach). Подсказки предупреждают, когда метода,
который называет вызов, нет в цепочке подсказанного класса, не сходится число аргументов или присваивается либо
передаётся значение другого класса.

## Документация
- [docs/ru/kc.md](docs/ru/kc.md) — язык KC, как компилировал Egosoft, формат объекта `STOR`, моды и сейвы,
  аннотации.
- [docs/ru/msci_manual.md](docs/ru/msci_manual.md) — **как писать MSCI-скрипты**: файлы и загрузка, текстовая
  форма, язык так, как его исполняет интерпретатор (выражения, вызовы, ожидание, прерывания, ошибки), тексты,
  горячие клавиши и команды, ловушки, проверка без игры, чек-лист, сквозной пример
  ([docs/examples/msci_hello](docs/examples/msci_hello)); справочник команд [AP](docs/msci_commands_ap.md),
  [FL](docs/msci_commands_fl.md).
- [docs/ru/msci.md](docs/ru/msci.md) — формат MSCI-скриптов, кодирование команд и условий, интерпретатор.
- [docs/ru/md.md](docs/ru/md.md) — текстовая форма Mission Director (`md dis` / `md asm`): синтаксис, сахар,
  пометки раскладки, проверки, подпись.
- [docs/ru/checking.md](docs/ru/checking.md) — проверка мода без игры: верификатор, эмулятор, проверка сейвов,
  что покрывают тесты.
- [docs/ru/screen.md](docs/ru/screen.md) — вывод на экран из KC: сцены, тела, рисуемые текстуры, пиксельные
  координаты, покадровый обработчик, что не работает; счётчик FPS.

## Разметка
`x3kc decompile --pcs` помечает каждый оператор адресом в коде (`// @0012fb`). Имена и комментарии пишутся в
рабочем JSON ([docs/ru/kc.md](docs/ru/kc.md#аннотации)), проверяются через `decompile --names mine.json`, а
`x3kc names pack` делает их переносимыми. Правки встроенных имён приветствуются: их сделали LLM-агенты по коду и
текстам игры, человеком они не вычитаны.

## Состояние и оговорки
- Полный круг проверен, изменённые объекты проверяются верификатором и эмулятором. Результат всех трёх видов
  обкатан в игре: изменённые KC-объекты, собранные MSCI-скрипты и файлы Mission Director, собранные из `.xmd`.
  Игра помечает себя как «modified» (подписи не совпадают).
- Комментарии, которые агенты привязали к адресу чужого метода, печатаются как `names: comment not placed`.
- `for (;;)` не поддерживается (пишите `while (1)`).

## Тесты
```
python -m unittest discover tests                      без файлов игры
X3_GAME="C:/Games/X3 Terran Conflict" python -m unittest discover tests   плюс объекты игры: полный круг, эмулятор
X3_FL_GAME="C:/Games/X3 Terran Conflict" ...           Farnham's Legacy (addon2) для тестов примера MSCI
X3KC_MD_AP=<dir> X3KC_MD_FL=<dir> ...                  штатные папки director для круга md (по умолчанию
                                                       game/ap/addon/director, game/fl/addon2/director из x3_src)
```

## Права
X3: Terran Conflict и X3: Albion Prelude — © Egosoft. В репозитории нет файлов игры и декомпилированного кода
игры: всё читается из вашей установки. Встроенные аннотации (имена, описания, комментарии), список имён нативов
и описания поведения нативов (`docs/natives`) — собственная работа, описывающая интерфейсы игры. Справочники
команд MSCI (`docs/msci_commands_*.md`) сгенерированы из таблиц команд игр и приводят строку синтаксиса редактора
каждой команды как описание интерфейса.

Лицензия MIT, см. [LICENSE](LICENSE).

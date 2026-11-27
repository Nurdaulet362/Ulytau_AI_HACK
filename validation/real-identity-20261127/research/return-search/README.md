# Поиск реального возврата автомобиля — 2026-11-27

Искомый сценарий: неподвижная камера; одна непрерывная запись; автомобиль стоит не менее 5 секунд, уезжает и возвращается на то же место, где снова стоит не менее 5 секунд. Склейки, циклическое повторение и назначенный исследователем FPS не принимаются как доказательство.

**Подтверждённого положительного примера в перечисленных проверках не найдено.** Это результат конкретного поиска ниже, не утверждение, что такого видео нет в интернете. Реальные файлы скачаны и просмотрены; близкие сценарии не переименованы в требуемый.

## Скачанные и визуально проверенные файлы

Рядом с каждым набором находятся contact sheets и `source-review.json` с SHA-256, URL, ограничениями и решением. Просмотр — регулярные выборки кадров, без inference. Контактные листы являются иллюстрациями проверки, не входными видео и не заменяют непрерывный файл.

| Источник | Локальный файл | Что наблюдается | Почему не положительный тест |
| --- | --- | --- | --- |
| [CDnet winterDriveway](https://changedetection.vitalab.usherbrooke.ca/dataset2014/) | `../cdnet-winterDriveway/winterDriveway.zip` | 2500 JPEG. Левая машина стоит, затем выезжает с подъездной дорожки, поворачивает на дорогу и покидает кадр. Проверен также хвост кадров 1700–2500. | Возврата в конце нет. Оригинальный FPS в архиве не указан, секунды не назначались. |
| [CDnet abandonedBox](https://changedetection.vitalab.usherbrooke.ca/dataset2014/) | `../cdnet-abandonedBox/abandonedBox.zip` | 4500 JPEG, перекрёсток, несколько машин останавливаются у светофора. | Идентичность возвращающейся машины по обзорной выборке не подтверждена; полного ручного ID-аннотирования нет. FPS не установлен. |
| [York Vision Lab — PETS](https://vision.eecs.yorku.ca/research/visual-tracking/) | `../pets-york/PETSVideoAndGroundTruth.zip` | Только 90 PGM кадров, ходящий человек и стоящие машины. README подтверждает 90 кадров. | Это короткая выборка PETS2001, не полный Dataset2 Camera2; возврата не видно. FPS/отдельная лицензия данных не найдены. |
| [Peter John Dunne / Lancashire, Fig 5.8d](https://knowledge.lancashire.ac.uk/id/eprint/7129/) | `../pets-lancashire/PETS2001-van.avi` | Реальный белый фургон: движение вправо, остановка у края, движение назад в боковой проезд, ещё остановка, затем движение влево. Контейнер 79.8 с / 5 fps. | Две остановки в разных местах. AVI — научная производная с рамкой графика и траекторией; исходный FPS не доказан. CC BY-NC-SA 3.0 указана для приложения на странице. |
| [BGSLibrary](https://github.com/andrewssobral/bgslibrary) | `../bgslibrary/{demo,video,video02,video03,mfc-video}.avi` | Пять реальных AVI: дорожное движение/highway; самый короткий 3.4 с. | Нет требуемых двух остановок/возврата. MIT относится к Software, первичная лицензия видеоматериалов отдельно не установлена. |
| [Intel sample-videos](https://github.com/intel-iot-devkit/sample-videos) | `../intel-samples/car-detection.mp4` и `person-bicycle-car-detection.mp4` | 30.16 с и 53.92 с: постоянная камера, машины проезжают по парковочной площадке. | Проезды короткие, двух остановок по 5 с не видно. Возможные отрицательные тесты. В репозитории лицензия CC BY 4.0. |

## Проверенные пути получения полного PETS / People-Car

| № | Источник / конкретная проверка | Результат доступа и граница вывода |
| --- | --- | --- |
| 1 | [Официальный PETS2001 Reading](https://www.cvg.reading.ac.uk/PETS2001/pets2001-dataset.html), исторические FTP `ftp.pets.rdg.ac.uk`, `ftp.cs.rdg.ac.uk/pub/groups/cvg/PETS2001/DATASET2/TESTING/` | Старые хосты недоступны/DNS; текущий полный файл не получен. Это не доказательство отсутствия других зеркал. |
| 2 | [IBM PeopleVision performance evaluation](https://www.research.ibm.com/peoplevision/performanceevaluation.html), старый `domino.research.ibm.com/comm/research_projects.nsf/pages/s3.performanceevaluation.html` | Первый URL 404; старый Domino timeout. Имя `PetsD2TeC2.avi` подтверждается публикациями и историческим каталогом, рабочий оригинальный download URL не найден. |
| 3 | [GitHub code search](https://github.com/search?q=PetsD2TeC2&type=code): exact `PetsD2TeC2.avi`, `PetsD2TeC2.avi http`, `filename:PetsD2TeC2.avi`, `filename:PETS2001`; repo search `PETS2001 in:readme` | Поиск точного AVI дал 0 результатов, обычный поиск — примеры C++ с локальным `D:/videos/PetsD2TeC2.avi`. Проверены деревья `ofere93/MotionDetection`, `ehand/UCFREU`, `plstcharles/litiv`, `gpsinghsandhu/Background-Subtraction-using-GMM`, `andrewssobral/bgslibrary`. Первые три — код/аннотации; GMM содержит другой PETS2009; BGSLibrary содержит просмотренные AVI. Бинарные файлы не обязаны индексироваться code search. |
| 4 | [SourceForge BGSLibrary](https://sourceforge.net/projects/bgslibrary/files/) и его [GitHub-репозиторий](https://github.com/andrewssobral/bgslibrary) | SourceForge listing не получен; GitHub recursive tree доступно. Все пять AVI в текущем дереве скачаны и проверены. Полного PETS2001 там нет. |
| 5 | [Hugging Face datasets API](https://huggingface.co/api/datasets?search=PETS2001&limit=20), также поиск PETS и people-car | Exact PETS2001 — пустой массив. Широкий PETS — преимущественно Oxford pets/другие нерелевантные наборы; подходящий dataset не найден. |
| 6 | [Zenodo API PETS2001](https://zenodo.org/api/records?q=PETS2001&size=5) | Найдена публикация с PDF, а не видеоданные; прямого видео нет. |
| 7 | [Internet Archive advanced search](https://archive.org/advancedsearch.php?q=PetsD2TeC2%20OR%20PETS2001&fl%5B%5D=identifier,title&output=json) | Несколько TLS handshake timeouts. Отсутствие архива не утверждается. |
| 8 | [Wayback CDX](https://web.archive.org/cdx/search/cdx?url=cvlabwww.epfl.ch/~xwang/Datasets/People_Car.zip&output=json) | Exact People_Car.zip — `[]`. Exact предполагаемого IBM AVI — `[]`, но исходный IBM download URL неизвестен, поэтому это слабая проверка. Wildcard IBM/EPFL — read timeouts. |
| 9 | [EPFL Tracking Interacting Objects](https://www.epfl.ch/labs/cvlab/research/research-surv/trackinteractobj/), опубликованный `http://cvlabwww.epfl.ch/~xwang/Datasets/People_Car.zip` | Страница доступна, авторский download host не резолвится. Другого рабочего mirror не найдено. GPL3 на странице относится к коду, не автоматически к датасету. |
| 10 | [Kyushu LIMU](https://limu.ait.kyushu-u.ac.jp/~resource/dataset/en/) | Для PETS размещены свои GT и ссылки на исходные изображения на старом FTP Reading, а не независимый доступный полный video mirror. |
| 11 | [CANTATA catalogue](https://www.hitech-projects.com/euprojects/cantata/datasets_cantata/dataset.html) и [FTP historical inventory](https://www.ftpstatus.com/site.php?name=ftp.cs.rdg.ac.uk) | Подтверждают существование/структуру наборов, но ведут на старый Reading; не обнаружен альтернативный бинарный файл. |
| 12 | [Yuanlu Xu — TIO paper/project](https://yuanluxu.github.io/), [CVPR2018 primary paper](https://openaccess.thecvf.com/content_cvpr_2018/papers/Xu_A_Causal_And-Or_CVPR_2018_paper.pdf) | Paper описывает 15 parking-lot и 22 plaza sequences, 30fps, но доступного dataset download на авторской странице не найдено. UCLA old author page и CVF HTML выдавали 403. Не скачано и не заявляется проверенным видео. |

## Самая предметная неподтверждённая зацепка

[NTU thesis, section 4.3](https://tdr.lib.ntu.edu.tw/bitstream/123456789/9476/1/ntu-97-1.pdf) описывает в PETS2001 Dataset2 Camera2 машину, которая покидает кадр и спустя несколько секунд возвращается. [Du et al., ACCV2006](https://iis.uibk.ac.at/public/papers/Du-2006-ACCV.pdf) обсуждает разворот автомобиля в кадрах 1300–1800. Это поддерживает поиск `PetsD2TeC2.avi`, но **не доказывает двух остановок по 5 секунд**, даже если файл удастся получить. В публикациях встречаются разные FPS производных, поэтому значение не переносится на ненайденный оригинал.

Исходные скачанные файлы не перекодировались, не склеивались и не подавались в приложение. Код приложения, API, модели и runtime не изменялись.

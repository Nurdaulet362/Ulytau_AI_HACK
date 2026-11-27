# Сторонние компоненты и материалы

Проверено 27 ноября 2026 года. Ниже перечислены основные компоненты MVP. Версии всего окружения сохранены в [requirements.lock](requirements.lock); зависимости, веса моделей и исходные видео загружаются отдельно и не включены в Git.

## Код и модель

| Компонент | Проверенная версия | Лицензия и первичный источник |
| :--- | :--- | :--- |
| RF-DETR, Roboflow и авторы проекта | `rfdetr==1.12.1` | [Apache-2.0 — LICENSE](https://github.com/roboflow/rf-detr/blob/develop/LICENSE) |
| RF-DETR Nano, веса детектора | `rf-detr-nano.pth` | [Apache-2.0 — официальная таблица лицензий моделей](https://roboflow.com/model-licenses/rf-detr) |
| Supervision, Roboflow | `supervision==0.32.3` | [MIT — LICENSE.md](https://github.com/roboflow/supervision/blob/develop/LICENSE.md), copyright © 2022 Roboflow |
| Trackers, Roboflow и авторы проекта | `trackers==2.6.0` | [Apache-2.0 — LICENSE](https://github.com/roboflow/trackers/blob/release/stable/LICENSE) |
| FastAPI, Sebastián Ramírez и авторы проекта | `fastapi==0.165.0` | [MIT — LICENSE](https://github.com/fastapi/fastapi/blob/master/LICENSE), copyright © 2018 Sebastián Ramírez |

Лицензии кода сверены с файлами `LICENSE` установленных пакетов. Для весов проверена лицензия именно **Nano detection**: условия других размеров и вариантов RF-DETR могут отличаться. Хеш использованных весов записан в материалах проверки и отчётах модели.

Этот перечень не заменяет лицензии самих пакетов и их транзитивных зависимостей. При распространении сборки с зависимостями сохраняйте относящиеся к ним тексты лицензий и уведомления об авторстве.

## Видеозаписи

| Источник | Авторство | Лицензия |
| :--- | :--- | :--- |
| [Road traffic – Asphalt and cobblestone road](https://commons.wikimedia.org/wiki/File:Road_traffic_%E2%80%93_cobblestone_road.webm) | Sounds of Changes; видео — Barbara Rezar Grilc; звук — Boštjan Troha; фото в описании источника — Dušan Oblak | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| [Traffic on a cobbled street — soundscape](https://commons.wikimedia.org/wiki/File:Traffic_on_a_cobbled_street_-_soundscape.webm) | Sounds of Changes | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| [Cars Passing by at Night](https://commons.wikimedia.org/wiki/File:Cars_Passing_by_at_Night.webm) | Maximilian Schönherr | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| [MEVA — Multiview Extended Video with Activities](https://mevadata.org/) | Kitware Inc. и Intelligence Advanced Research Projects Activity (IARPA) | [CC BY 4.0 — лицензия набора](https://mevadata.org/resources/MEVA-data-license.txt) |

Учебный пример из Словении — интервал **40–60 секунд**, уменьшенный до 720p, перекодированный в H.264, без звука. Аналитические наложения и полигон добавляются приложением. Полная атрибуция, описание изменений и контрольные суммы: [SOURCES.md](data/samples/SOURCES.md) и [sources.json](data/samples/sources.json).

MEVA использован для локальных проверок смены машин и кандидата возврата. Обрезки и составной вход описаны в [отчёте](validation/real-identity-20261127/REPORT.md); оригиналы и производные видео не включены в репозиторий. Лицензионный текст сохранён [в материалах исследования](validation/real-identity-20261127/research/meva/LICENSE-MEVA-dataset.txt).

Запись **Video_001** из [Background Models Challenge](https://backgroundmodelschallenge.eu/) использована для локального исследования. Общая лицензия на её публичное распространение не установлена. Видео, извлечённые кадры и производные клипы BMC не публикуются; в репозитории остаются параметры, хеши и результаты проверки.

При публикации изменённых медиаматериалов указывайте источник, авторство, лицензию и изменения. Для производных видео из источника CC BY-SA 4.0 также действует условие ShareAlike. Лицензии медиа независимы от лицензий программных компонентов.

## Собственный код проекта

Общая лицензия собственному коду Yellow Line Guard пока не назначена. Перечисленные выше лицензии относятся к соответствующим сторонним компонентам и материалам.

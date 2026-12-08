# Ошский · итог офлайн-проверки 5.1

Основа be1a60b, Windows, Simple-SCADA Editor 2.6.15, 08.12.2026. Сохранён предыдущий результат в соседнем каталоге before-be1a60b. Итоговый проект `E:\Ошский_диагностика_8ad7a68\ui-4439010\oshsky_ui_review_20261208\Project.spr`. Уменьшена высота полосы метрик обзора со 164 до 106, таблица поднята на 75 пикселей; станция подписана «Ошский». В диагностике сводка ПЛК и независимый Service располагаются рядом, технические слова и справка ниже. На странице команд увеличена область результата. Исходные карточки, четыре символа и действия кнопок сохранены.

Компилировать все → Save → закрытие Editor PID 13972 → открытие с диска в новом Editor PID 6376. Полный холст 1920×1080 снят на экране 1366×768, 96 DPI, детали при 100%. Использована отдельная копия 04_osh_be1a60b_FIXTURE. Вручную заданы согласованные подписи для свежего ПЛК и просроченного Service, останова, неизвестных F/I при доступной наработке, ошибки 9, работы, пяти событий, черновика и ожидания по заявке. Это проверка размещения текста. Кнопки в Editor имеют проектный вид. Реальный Enabled, таймеры, прохождение заявки и просмотр архивных данных остаются для Client. Второй DPI не проверялся.

## Проверка исходников

Сравнены ID, имена, метаданные и хеши тел всех 107 записей. 106 совпали целиком. В OperatorConsole три участка изменяют только текст: состояние ПЛК/Service, подтверждённую причину аварии и неизвестное значение сводки. Полные хеши тел сохранены приватно в audit-be1a60b/scripts.json. [Точный UI-diff](assets/oshsky-ui-be1a60b/OperatorConsole.diff).

## Сообщения и тренды

Messages.smg — 7 полей UInt32 со сдвигом +32. Смещения в байтах: 286, 403, 512, 621, 731, 866, 1001. Все остальные байты совпадают.

Trends.str — 25 полей UInt32 со сдвигом +16. Смещения в байтах: 99, 189, 320, 449, 578, 661, 788, 877, 994, 1076, 1208, 1280, 1402, 1484, 1616, 1688, 1810, 1892, 2024, 2096, 2218, 2300, 2432, 2504, 2626. Все остальные байты совпадают.

У семи причин сохранён источник codex.Device1.AlarmLo. Биты 3, 6, 7, 8, 10, 11, 12 соответствуют недостоверному давлению, отсутствию готовности ПЧ2–4 и отсутствию связи/ожиданию опроса ПЧ2–4. Проверены текст, условие и свойства состояний в Editor относительно исходной копии. При сравнении свойств семи выбранных состояний области инспектора совпали. В редакторе трендов проверены состав групп и свойства 13 рядов. Для тока насоса 2 выполнена дополнительная визуальная сверка пары кадров: R4SeriesI2, TrendVfd2CurrentA, 0…6553.5 А, формат 0.0. Настройки архива и файлы переменных не менялись. Назначение изменившихся сериализованных слов по формату производителя не установлено. Проверка не включала реальные историю и квитирование Client.

## Снимки Editor

- [alarm-properties](assets/oshsky-ui-be1a60b/alarm-properties.png)
- [compile](assets/oshsky-ui-be1a60b/compile.png)
- [controls](assets/oshsky-ui-be1a60b/controls.png)
- [diagnostics](assets/oshsky-ui-be1a60b/diagnostics.png)
- [fixture-controls](assets/oshsky-ui-be1a60b/fixture-controls.png)
- [fixture-detail](assets/oshsky-ui-be1a60b/fixture-detail.png)
- [fixture-station](assets/oshsky-ui-be1a60b/fixture-station.png)
- [fixture-window](assets/oshsky-ui-be1a60b/fixture-window.png)
- [overview-detail](assets/oshsky-ui-be1a60b/overview-detail.png)
- [overview](assets/oshsky-ui-be1a60b/overview.png)
- [save](assets/oshsky-ui-be1a60b/save.png)
- [station](assets/oshsky-ui-be1a60b/station.png)
- [trend7-before](assets/oshsky-ui-be1a60b/trend7-before.png)
- [trend7-candidate](assets/oshsky-ui-be1a60b/trend7-candidate.png)
- [trends-native](assets/oshsky-ui-be1a60b/trends-native.png)

## SHA256 итоговых файлов

- Project.spr: `d5cc532719cb90c08f88ad998c27c27ee57191c0c238816be2364cb223c0607c`
- Pages.spg: `1618413c7cae8c95baca69a66cd5c814f6c4dbf87df684fe6884b672ed255e09`
- Windows.swn: `6ee1b883dca025344da4889a3b21c74417aee301f7f65109685729b814e98bc9`
- Scripts/Scripts.ssc: `219e66a020b33f6b458db1caecdf6a5c5a80ed2b181dafa914399a3882b5d8f6`
- Messages.smg: `d14fbcba1d63c96604daba59a70de761e83bf281644d63b8a8b293cead2ca5ca`
- Trends.str: `ce7fcde77c0a502d9ce3b2ea91561982da3b707c5477e83fef584f1a6272773e`

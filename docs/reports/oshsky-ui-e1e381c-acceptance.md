# Ошский · визуальная проверка 08.12.2026

Основа задания e1e381c. Продолжена копия `E:\Ошский_диагностика_8ad7a68\ui-4439010\oshsky_ui_review_20261208\Project.spr`. Исходная clean побайтно сверена с резервной копией. Предыдущее оформление кандидата сохранено в соседней папке pre-symbols.

Simple-SCADA Editor 2.6.15.0. Выполнены «Компилировать все», Save, закрытие собственного Editor и независимое открытие. Для итогового открытия использован новый процесс PID 1284. Проект 02_osh_verified_4439010 в каталоге Editor является junction на указанный каталог E:. После съёмки собственный Editor закрыт.

Четыре нейтральных TM_Image на странице станции и четыре в окне. Текстура OshskyReviewPump20261208.png в пользовательской Pictures является точной копией pump-neutral.png из Git. Роль, состояние, частота, ток и наработка остаются динамическими. Ссылка в журнал и новая уставка подписаны отдельно. Строка связи показывает существующие Reason и DiagRadioNote, строка аварии выводит ненулевой код из карточки ПЧ при AnyFault. В истории используется исходный R4RecentEvents с пределом 5, окно получает тот же текст. Синтетические подписи введены только в отдельной 03_osh_ui_FIXTURE_4439010. Проверены одновременно останов с нулями, неизвестность, ошибка 9, работа с 50.0 Гц, длинная наработка и пять строк.

Из 107 записей Scripts.ssc изменён только OperatorConsole и только формирование отображаемого текста. У черновика ProcessSpDraft цвет по-прежнему задаётся Enabled в таймере и копируется в окно. Обработчики команд, теги, права и пороги сохранены. После штатного Save также изменились сериализованные слова в Messages.smg и Trends.str при прежней длине файлов. Их поведение в запущенном Client не проверялось.

Холст станции 1920×1080, окно 1247×699, дисплей 1366×768, DPI 96. Полный вид в Editor при уменьшении, детали при 100%. Кадры остальных вкладок и окна сняты в ходе проверки, до финального переименования заголовка. Живой опрос, команды, архивные переходы в Client, второй DPI и фактическое обновление оформления таймером остаются непроверенными. Службы и HMI не переключались.

- [before-full](assets/oshsky-ui-4439010/before-full.png)
- [station-full](assets/oshsky-ui-4439010/station-full.png)
- [station-detail](assets/oshsky-ui-4439010/station-detail.png)
- [fixture-full](assets/oshsky-ui-4439010/fixture-full.png)
- [fixture-detail](assets/oshsky-ui-4439010/fixture-detail.png)
- [window-full](assets/oshsky-ui-4439010/window-full.png)
- [overview-full](assets/oshsky-ui-4439010/overview-full.png)
- [diagnostics-full](assets/oshsky-ui-4439010/diagnostics-full.png)
- [alarms-full](assets/oshsky-ui-4439010/alarms-full.png)
- [trends-full](assets/oshsky-ui-4439010/trends-full.png)
- [settings-full](assets/oshsky-ui-4439010/settings-full.png)
- [cascade-full](assets/oshsky-ui-4439010/cascade-full.png)
- [controls-full](assets/oshsky-ui-4439010/controls-full.png)
- [compile-final](assets/oshsky-ui-4439010/compile-final.png)
- [save-final](assets/oshsky-ui-4439010/save-final.png)

- Project.spr: `d5cc532719cb90c08f88ad998c27c27ee57191c0c238816be2364cb223c0607c`
- Pages.spg: `afa3eaca6e034bd64206812cf00fe5f8fe001b75703659fc0e01a7688bbcd3e8`
- Windows.swn: `6ee1b883dca025344da4889a3b21c74417aee301f7f65109685729b814e98bc9`
- Scripts/Scripts.ssc: `14a11efbd8ed846254340b454682c3de5a702ae7022b944e93433a15a5c22db8`

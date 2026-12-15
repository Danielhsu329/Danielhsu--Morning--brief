# Weekly Post-Mortem

晨報先封存，Python 再獨立取價與評分。此模組只寫研究檔案，沒有交易或部署權限。請勿為了覆盤呼叫 publish_brief.py，該程式是既有的 Git 發布入口。

## 每日交接

首次使用時，在執行晨報和週報的同一個 Python 環境執行 `python -m pip install -r requirements-handoff.txt`。兩份交接檔採 JSON Schema Draft 2020-12，另檢查時區、真實曆日、ISO 週次、權重加總、重複 ID、價格與損益比、引用關係及異常狀態。完整規格見 [週報與晨報交接](HANDOFF.md)。

沿用 v2 的 data/YYYY-MM-DD.json 與 manifest.json。當天的觀點作者提供同日計畫，放在工作區外。以下數字只示範介面。情境 ID、順序及 Pair ID 要與正文一致，機率與進出價由正文抽取。

### 撰稿前先算數值

在台北當天盤前執行下列步驟。第一步會連線並更新行情快取，第二步只讀行情及未封存的 v2 草稿，另寫數值稿。草稿提供 meta 日期、Block 1 指標、Block 2、Block 4 兩腿代號與 entry / target / stop。輸出檔不得覆寫已存在且內容不同的檔案。

```powershell
python scripts/fetch_quant_metrics.py
python scripts/precompute_qa.py ..\draft.json ..\numbers.json
```

以 numbers.json 補寫文字，保留 qa_inputs、現貨比值、損益比、跨式合計與隱含幅度，再存成當天日檔並更新 manifest。配對、跨式使用正股收盤價。資料日期分別比對 us_trade_date 及 tw_trade_date。發布前另與 quant_latest.json 核對；資料缺漏、盤後價或快照遭修改都會阻斷。舊版資料收集器沒有 regular_closes 和完整樣本數，第一次須以新版本取數。

### 台股籌碼的交易日與口徑

fetch_quant_metrics.py 會先執行台股增量回補。日常依上面的取數、預算、撰稿及送驗順序即可。只更新籌碼或重播指定日期時，可分別執行以下命令。歷史重播請使用獨立目錄，避免覆蓋較新日期的快照。

```powershell
python scripts/backfill_tw_chips.py
python scripts/backfill_tw_chips.py --as-of 2026-12-14 --data-dir ..\tw-chip-replay
```

以台北 16:00 為當日資料可用的最早檢查時間。此時間之前只查至前一曆日，再以證交所實際交易日為準。程式只使用 Python 標準庫，每次檢查最近 65 個交易日。已結束月份的交易日曆會快取，缺日才補查現貨與期貨。未結算、缺值、欄位不符或金額無法勾稽時，保留上次完整 JSON 並報錯。月初尚無交易時會查前月，第一天與假日不補零。

| Block 01 指標 | 資料來源與算法 |
| --- | --- |
| TW_FOREIGN_BUY_RATIO | [TWSE BFI82U](https://www.twse.com.tw/zh/trading/foreign/bfi82u.html) 外資及陸資淨買超加外資自營商，除以 [FMTQIK](https://www.twse.com.tw/zh/trading/historical/fmtqik.html) 成交額。分子與分母均用元，轉為百分點。分母含大盤、零股、盤後定價及鉅額交易。外資自營商不再重複計入三大法人合計。 |
| TW_FOREIGN_TXF_NET_OI | [TAIFEX 區分各期貨契約](https://www.taifex.com.tw/cht/3/futContractsDate) 的臺股期貨外資及陸資多方未平倉減空方未平倉，單位為口。一次至多查 25 個曆日，排除小台與微台。 |
| TW_FOREIGN_TXF_OI_CHG | 前一列相鄰兩個正式交易日的差值。60 筆單日變化需要至少 61 筆水位。正值代表淨部位增加，可能來自多單增加或空單減少。 |

data/tw_chip_history.csv 保存現貨金額明細與期貨水位。data/tw_chip_zscore_latest.json 保存日期、原始值、取數口徑和三個指標。各用最近 60 筆含當日的樣本標準差計分，顯示至小數二位，與晨報共用 |Z| ≥ 1.50 的亮燈規則。門檻只描述統計異常。當天所有數值取自同一批次，撰稿前由 precompute_qa.py 寫進 Block 01。其他建置器可透過 qa_inputs.prepare_chips 進行相同步驟。

送驗時從 CSV 重算並核對當日前的完整視窗、取數快照、晨報數字、樣本數及亮燈。封存檔另含 latest_raw 和 zscore_metrics，亮燈才進入週報 48 小時追蹤。2026-12-15 舊版 4.05% 使用一般盤成交額，新版回算 2026-12-14 的 3.90% 採 FMTQIK。兩種分母分開保存，不溯改舊稿或回填當時未發布的訊號。

### 送驗及封存

```json
{
  "date": "2026-12-16",
  "variant": {"thesis_id":"VAR-20261216","long_ticker":"AVGO","short_ticker":"ORCL","expected_dir":"UP","horizon_days":5},
  "event_matrix": {
    "event_name":"TEST_ONLY","release_at":"2026-12-16T21:30:00+08:00",
    "metric_scope":"CORE_MOM","series":"WPSFD49104","period":"2026-11","tick":0.1,
    "tx_session":"2026-12-17","tx_contract":"202701",
    "scenarios":[
      {"id":"A","min":null,"max":0,"us10y_bps":[-15,-10],"spx_pct":[1.5,2.2],"tx_night_pts":[100,400]},
      {"id":"B","min":0.1,"max":0.2,"us10y_bps":[-3,3],"spx_pct":[-0.3,0.6],"tx_night_pts":[-100,100]},
      {"id":"C","min":0.3,"max":null,"us10y_bps":[6,10],"spx_pct":[-1.4,-0.8],"tx_night_pts":[-400,-100]}
    ]
  },
  "pairs":{"PAIR-US-01":{"trigger":"LIMIT"},"PAIR-TW-02":{"trigger":"OPEN"}}
}
```

```powershell
python scripts/build_v2_data.py ..\today-plan.json
python scripts/validate_brief.py
python scripts/build_v2_html.py
```

第一步在台北當天 09:00 前及事件發布前，檢查日檔並記錄 QA，通過才封存 data/audit/brief_YYYYMMDD.json 及更新 latest。無參數建置器只適用 12/15。其他 v2 建置器也要經過 daily_handoff.policy 與 project，封存前再比對交接狀態。缺少基準或基準過期會進入只減不加模式。測試與日常複查使用不帶 --seal 的驗證命令。

| 檢查 | 發布條件 |
| --- | --- |
| 財報 | accounting_audit 以 USD bn 填寫。單季營收 200B 為本系統內控門檻。檢查共識、分部、FCF + CapEx 與 CFO 利潤率。有提供前季營收及市值時加驗 prev_quarter_rev_usd_bn、market_cap_usd_bn。 |
| Pair | 收盤比值相對誤差 ≤ 0.5%，止損 < 進場 < 目標。v2 損益比保留 0.03 絕對誤差上限並核對文字。 |
| 事件 | PPI、CPI、PCE 的標題及每個情境須明列口徑。接受 HEADLINE_MOM、CORE_MOM、NARROW_CORE_MOM、HEADLINE_YOY、CORE_YOY。機率合計 1，區間依序排列且不重疊。 |
| 跨式 | 以十進位檢查權利金加總，差逾半美分或幅度差逾 0.05 個百分點即退回。履約價偏離逾 0.5% 或兩腿不對稱逾 20% 時警告。 |
| Z 值 | 以有效觀測筆數計算。新指標用 source_key 對應收集器欄位。無統計樣本的純描述請留空 zscore。不足 20 日禁止亮燈，20 至 59 日或不足 20 日未亮燈均標低信心。 |

ERROR 以狀態碼 1 阻斷。WARNING 允許通過，將 LOW_CONFIDENCE 及規則清單寫進 qa_summary，並在首頁與存檔頁顯示警告。發布驗證不自動修正數字。附件的扁平格式可用 brief_qa.run_v2_qa_gate 單獨驗證。

每次正式送驗在 data/audit/qa 及 data/audit/qa_audit_log.jsonl 留下相同的 attempt_id、時間、規則、級別、來源欄位和筆數。週報以識別碼去重，副本衝突時停止。依台北日期第一筆計首過率，警告不算失敗，僅錯誤列入來源與規則排行。來源指觸發檢查的資料欄位，不能單憑次數判定供應商責任。試跑與成功封存後的重複驗證不增加成功次數。正式發布前應將日檔、封存與收據一起提交至可信任版本庫，留存當時的 commit SHA。雜湊可發現變動，不能代替可信時間戳或防止有寫入權者同時重製所有收據。

2026-12-15 已先發布，後補的欄位固定為 BACKFILL，不進入正式分母與調參。沿用原三格聯合條件及 25/50/25，未涵蓋的組合列缺口。10Y 由正文基準 4.86% 換算，SPY 沿用原跨式門檻，未預寫的 SPX、台指夜盤不補猜。台股參考價只供示範，無券商成交證據。

## 每週六

台北時間 06:00 後從專案根目錄執行。程式預設抓最近週五。可選 --baseline 指定未調整的下週基準、--observations 指定獨立觀測、--weekly-html 指定有 main 的週報原稿、--out 指定私有歷史目錄。

```powershell
python -m unittest discover -s tests -v
python scripts/post_mortem_engine.py
python scripts/post_mortem_engine.py --replay post_mortem_runs/2026-12-18/inputs.json
```

輸出在 post_mortem_runs/週五日期/。inputs.json 保存預測、獨立觀測、週基準、異常佇列與前三週必要紀錄。scores.json 保存可重播結果，mistakes.json 僅含錯題。原試算檔改名 weekly_feedback.json，正式週基準由週日定稿流程寫入 state/weekly_anchor.json。weekly.html 會複製同週六 archive/weekly/YYYYMMDD.html 並在 main 首段嵌入覆盤，沒有原稿則產生獨立版。來源有缺口時仍會產出並回傳 2，切勿當作完整驗收。重跑使用原快照，補正須另存新目錄並保留舊版。只可將 mistakes.json 交給文字模型產生兩行檢討，透過 --summary 傳入純文字檔。模型不讀寫評分與參數，無模型時直接列出前兩項錯題。

### 資料口徑

- Yahoo Chart 同市場日收盤與同步五分鐘報價。以 ^GSPC 或 ^TWII 的交易日計算到期，方向報酬為比值漲跌幅乘方向，非風險因子回歸。14 日真實波幅取同步比值當日範圍含昨收，再以入場日收盤正規化。五分鐘取樣不能重建逐筆極值。正常時段美股少於 66、台股少於 46 筆或缺開盤資料時列缺口，兩腿日曆同時確認美股半日市時改要求 42 筆中的 36 筆。停牌、拆分、資料斷檔須查原始市場資料。
- 機率使用正規化有序 RPS。情境上下界含端點，按最小單位連續。只對單向預測檢查反向，10Y 採文字規格嚴格超過反向 5 bp，股票與台指按方向反轉。跨零區間落空不直接定為脫鉤。^TNX 以百分點差乘 100，^GSPC 按收盤百分比，[期交所](https://www.taifex.com.tw/cht/3/futDailyMarketReport)按事前指定交易歸屬日與 TX 合約取盤後漲跌點數。日收盤反應不證明因果。
- [BLS](https://www.bls.gov/ppi/) WPSFD49104 與 WPSFD4 用相鄰季調指數算月增，四捨五入至 0.1 個百分點。依 P 註記區分週末可得初值與終值。其後 200 天內重查終值，另列 revisions，不改寫原週傳導或重複調參。其他事件用獨立來源的 prints，不能拿預測值補實績。
- Pair 每週同一 ID 僅採第一次計畫。LIMIT 達標才模擬進場，OPEN 用當日開盤。停損採第一筆觀察價，跳空可超過 1R，停利封頂，週末平倉。盤後反彈獨立計算。相對比值模擬不含費用、借券與滑價，等權週報酬依已建倉樣本平均，再按週複利。
- Z 訊號採 |Z| ≥ 1.5。48 小時內回到 |Z| < 1 且其後未再亮燈才算誤報，最後六小時缺觀測則列缺值。紅線只計有收據的觸發項，缺件另列。四週各有到期樣本才檢查命中率。低於 40% 時基準上限乘 0.90，未提供 active_exposure_cap_pct 則只交付倍率。連續兩次停損後均反彈超過 1.5R 時，下週計畫須提供各組 ratio_atr14，Block 4 停損距離至少為該值 1.5 倍，正文與風報比不合即退回。所有調整限研究流程。

### 外部觀測

--observations 可讀下列獨立紀錄。若缺資料，顯示待補。私有回執、原始行情與檢討請勿提交公開倉庫。

```json
{
  "prints":{"EVENT_ID":{"metric_scope":"RATE_PCT","release_at":"2026-12-16T21:30:00+08:00","value":3.5,"vintage":"FINAL","source":"official release ID"}},
  "executions":{"2026-12-16":{"trigger ID":{"executed":true,"receipt":"execution log ID"}}},
  "z_observations":[{"at":"2026-12-18T08:25:00+08:00","source":"independent feed ID","values":{"metric name":0.4}}]
}
```

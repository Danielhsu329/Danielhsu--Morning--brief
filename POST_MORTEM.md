# Weekly Post-Mortem

晨報先封存，Python 再獨立取價與評分。此模組只寫研究檔案，沒有交易或部署權限。請勿為了覆盤呼叫 publish_brief.py，該程式是既有的 Git 發布入口。

## 每日交接

沿用 v2 的 data/YYYY-MM-DD.json 與 manifest.json。當天的觀點作者提供同日計畫，放在工作區外。以下數字為介面範例，不是歷史實績。情境 ID、順序及 Pair ID 要與正文一致，機率與進出價由正文抽取。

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

第一步在台北當天 09:00 前及事件發布前，核對日檔、更新 latest、記錄 QA 並建立 data/audit/brief_YYYYMMDD.json。舊的無參數建置器只適用 12/15。其他 v2 建置器可直接呼叫 daily_audit.bind_forward，再執行 validate_brief.py --seal。無 --seal 的檢查不計首過率。QA 收據按日及嘗試時間寫入 data/audit/qa。正式發布前應將日檔、封存與收據一起提交至可信任版本庫，留存當時的 commit SHA。雜湊可發現變動，不能代替可信時間戳或防止有寫入權者同時重製所有收據。

2026-12-15 已先發布，後補的欄位固定為 BACKFILL，不進入正式分母與調參。沿用原三格聯合條件及 25/50/25，未涵蓋的組合列缺口。10Y 由正文基準 4.86% 換算，SPY 沿用原跨式門檻，未預寫的 SPX、台指夜盤不補猜。台股參考價只供示範，無券商成交證據。

## 每週六

台北時間 06:00 後從專案根目錄執行。程式預設抓最近週五。可選 --baseline 指定未調整的下週基準、--observations 指定獨立觀測、--weekly-html 指定有 main 的週報原稿、--out 指定私有歷史目錄。

```powershell
python -m unittest discover -s tests -v
python scripts/post_mortem_engine.py
python scripts/post_mortem_engine.py --replay post_mortem_runs/2026-12-18/inputs.json
```

輸出在 post_mortem_runs/週五日期/。inputs.json 保存預測、獨立觀測、來源與前三週必要紀錄，scores.json 保存可重播結果，mistakes.json 僅含錯題，weekly_anchor.json 給次週同目錄的建置器讀取。weekly.html 會複製同週六 archive/weekly/YYYYMMDD.html 並在 main 首段嵌入覆盤，沒有原稿則產生獨立版。來源有缺口時仍會產出並回傳 2，切勿當作完整驗收。重跑使用原快照，補正須另存新目錄並保留舊版。只可將 mistakes.json 交給文字模型產生兩行檢討，透過 --summary 傳入純文字檔。模型不讀寫評分與參數，無模型時直接列出前兩項錯題。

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

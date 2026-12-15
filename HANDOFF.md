# 晨報與深度策略週報交接 v2.0.0

## 狀態與權責

| 檔案 | 寫入端 | 使用方式 |
| --- | --- | --- |
| state/weekly_anchor.json | 週日定稿程序 | 晨報只讀。週中用記憶體套用限制。 |
| state/daily_exceptions.json | 晨報新增或更新 OPEN 項目，週日定稿程序消費及換週 | 每日以日期、類別、實體組成的鍵去重。週六完整凍結後再計分。 |
| state/observations/YYYY-MM-DD.json | 獨立觀測輸入 | 盤前或盤後由資料提供端交付。禁止把 LLM 產出的實得 R 或命中率當觀測值。 |
| archive/handoff/YYYY-Www/ | 週日定稿程序 | 保存前一版基準與已消費佇列。 |
| post_mortem_runs/YYYY-MM-DD/ | 週六覆盤程序 | 保存輸入、分數、錯題、週報和參數建議。 |

每日與每週程序要共用同一個持久工作目錄。上述運行狀態不進 Git，單獨的新 clone 不會含正式政策。日報與週報的 Python 入口分工搭配程序檔案鎖，不能防止另有作業系統寫入權的人直接改檔。交接檔須由可信帳戶管理。程式不連券商，不下單，不會自行排程。

### 初始狀態

從未核定過週基準時，晨報顯示 STALE ANCHOR、禁止新開多單，並將 QA_GATE_FAILURE 寫入保留的 v0 診斷佇列。v0 不得作為正式週基準。週日首次定稿後，診斷佇列放在原週次的 uninitialized 子目錄。已有基準但過期時，保留原參數，停止加碼並記錄失效。若既有佇列缺失、綁錯基準或格式不合法，停止送驗，保留原檔待核對。

## 離線重播 2026-W51

安裝 requirements-handoff.txt 後，在專案根目錄執行以下指令。測試固定使用台北時間，透過週日定稿與每日寫入程序在暫存目錄重建交接狀態，不讀寫正式 state/。

```powershell
python tests/test_handoff_w51.py
```

[週基準](tests/fixtures/2026-W51/state/weekly_anchor.json) 與 [三筆異常](tests/fixtures/2026-W51/state/daily_exceptions.json) 僅供測試，請勿複製到正式目錄。信用異常從 −1.86σ 更新到 −1.92σ 只發生在測試副本。PAIR-TW-02 模擬停損會讓晨報移除該組，週報沒有獨立成交資料時不計入績效。ORCL 證偽應在週報指標前顯示重評警示。

範例的三道紅線共需四項觀測值，分別為 US10Y_YIELD_PCT、TWII_CLOSE、TW_MARGIN_MAINT_RATIO_PCT 與 HYG_LQD_20D_ZSCORE。測試使用控制值。任一必要觀測缺漏時，即使基準仍有效也只減不加。60 日 Z 值不能替代 20 日 Z 值。

VOL_CREDIT_SPIKE 以來源交易日和完整指標名稱建鍵，created_at 另記台北寫入時間。美股休市沿用同一收盤日，同一指標只更新一次。HYG_LQD_20D_ZSCORE 為 HIGH，HYG_LQD_60D_ZSCORE 為 CRITICAL 並強制週末重評。台指期淨未平倉及單日增減也各自建鍵。HARD_TRIGGER_BREACH 仍按紅線代號去重。

所有類別共用 build_idempotency_key。遇到同鍵不同 metric_name，整批拒寫並回報「冪等鍵碰撞阻斷」。舊版 HYG_LQD、HYG_LQD_20D、HYG_LQD_60D 僅在同一日期與視窗的 OPEN 訊號再次送達時轉換。對應不唯一時停止寫入，已消費或已撤銷的紀錄不得重開。讀取舊檔不會回寫或補造歷史訊號。

## 每日六階段主控

[run_daily_brief.py](scripts/run_daily_brief.py) 依序讀取週基準與結案清單、取得行情、組裝晨報、執行 QA、預演異常寫入、渲染與本機封存。單次執行持有互斥鎖，正式寫入前重讀基準、異常、觀測及索引，若已變更則中止。正式驗證失敗會留下 QA 稽核紀錄與 QA_GATE_FAILURE，當次市場訊號和頁面不會發布。

1. 準備 `inputs/daily_narrative_YYYYMMDD.json`。頂層 `draft` 放含 meta 與 tactical_v2 的完整未簽章 v2 晨報，`plan` 放 [覆盤計畫](POST_MORTEM.md) 所需欄位。也可將計畫放在未簽章晨報的 audit_hooks。請使用當日稿件，已封存的預測不得重用。
2. 可在隔離目錄先跑以下指令。第一行重播 12 月 15 日 BACKFILL，僅驗證舊封存，不產生前瞻預測。第二行示範完整流程，需另備 12 月 16 日稿件及當日快照。第三行以暫存目錄和測試資料覆蓋六階段，無需正式資料。

```powershell
python scripts/run_daily_brief.py --brief-date 2026-12-15 --skip-fetch --dry-run
python scripts/run_daily_brief.py --brief-date 2026-12-16 --skip-fetch --dry-run
python tests/test_daily_pipeline.py
```

`--skip-fetch` 讀取 data/ 下的 quant_latest.json、tw_chip_history.csv 與 tw_chip_zscore_latest.json，從同批行情產生 us_hf_metrics_latest.json。舊快照缺少 20 日或 60 日證據時須重新取數。事件日可用當日到期合約，其餘至少剩兩天。W51 融資維持率仍須由當日觀測檔提供。兩腿同日收盤比值觸及停損或目標時可結束追蹤，週末仍需獨立成交證據才能計入績效。

`--dry-run` 僅寫 staging/ 與 logs/。logs/daily_pipeline_history.jsonl 記錄階段耗時及失敗位置，logs/qa_audit_log.jsonl 區分預演與正式驗證。預演不計入 QA 首過率。正式執行使用 `python scripts/run_daily_brief.py`，限台北時間當日週一至週五 09:00 前完成，每日只封存一次。正式輸出沿用 data/YYYY-MM-DD.json 與 data/audit/，並產生 data/briefs/brief_YYYYMMDD.json、archive/daily/YYYYMMDD.html、原有歷史頁與首頁。主控不推送 Git、不部署網站、不建立排程。

## 日間

依 [每日交接](POST_MORTEM.md) 執行取數、預算、撰稿與送驗。預算時只讀狀態，送驗和封存前重新核對並留下異常。依 [weekly_anchor.schema.json](schemas/weekly_anchor.schema.json) 解析週一至週五的配置、配對與事件。每一組 Pair 的代號、兩腿與價位須吻合，現價、10MA 回檔及 20 日突破分別對應 OPEN、LIMIT 及 BREAKOUT。ATR_1_5X 的計畫需另帶 ratio_atr14，驗證停損距離至少達 1.5 倍或週報指定的更高倍數。未核定及已結案的 Pair 從晨報移除。倉位上限的調整採相對百分比，例如上限 60% 調降 10% 得 54%。Z 值以核定門檻亮燈，原始行情快照保留當時的 1.5σ 基準。

每日已封存後，可執行以下命令更新當日異常；不改動早上的封存。交易日及切換時間採 Asia/Taipei。此入口只在週一至週五執行。

```powershell
python scripts/daily_handoff.py
```

觀測檔可省略。以下為虛構的欄位示例，ID 須與實際核定基準相符。

```json
{
  "date": "2026-12-16",
  "metrics": {"OAS": 310},
  "positions": {"PAIR-TW-02": {"ratio": 1.58, "manual_abort": false}},
  "falsifications": [
    {"house_view_id": "HV-A", "metric": "FCF", "value": -5, "operator": "LT", "threshold": 0}
  ],
  "prints": [
    {"brief_date": "2026-12-16", "actual_print": 0, "us10y_bps": 8, "spx_pct": -0.4}
  ]
}
```

- VIX 及 HYG_LQD 自取數器取得。其他紅線讀 metrics，次要條件與主要條件均須成立。缺少必要紅線觀測時鎖定只減不加。HARD_STOP 在該週維持保護。
- positions 只放已建立的部位及實際觀察到的退出比值。依週基準的進場及停損推算 R。此值用於交接，週報績效仍由獨立行情重算。未提供觀測就不臆測成交。
- prints 只能驗證已公布且有當週晨報封存的事件。傳導反向時，連結對應投資假說。財報門檻與實績由獨立資料端提供。沒有來源的事件不會自動生成。
- [daily_exceptions.schema.json](schemas/daily_exceptions.schema.json) 規定異常格式。相同鍵重跑只更新一筆，已消費或已撤銷的紀錄不能由晨報重開。

## 週末

週六執行 post_mortem_engine.py。OPEN 項目會列入強制議程，重大項目及需重評事件在最上方亮紅框，相關假說先列入證偽台帳。重播只使用 inputs.json 的當時版本。若週末有新增異常，須以新的 --out 重取並審閱，舊版分數無法消費新增項目。

### 週日六階段管線

先執行 `python -m pip install -r requirements-handoff.txt`。以下以 2026 年 12 月 20 日交接 W51 至 W52 為例。三種定稿入口擇一使用，不要先用單獨換週指令清空當週佇列。

1. 確認正式目錄的週基準與異常佇列配對，並核對 data/audit/ 的晨報封存與原始資料。至少要有一份當週封存。不能把 W51 測試檔用於正式換週。
2. 取得同一工作目錄的 post_mortem_runs/2026-12-18/inputs.json 與 scores.json。週日離線重算並逐項比對，不讀取新的市場行情。若週六結果存於其他目錄，可用 --frozen-dir 指向該次完整封存。缺少封存、來源錯誤、DATA_GAP、異常佇列或晨報已改動都會中止。未到驗收日的 PENDING 不計績效。
3. 在 inputs/weekly_strategy_draft_2026-W52.json 放入未套用本輪回饋的完整策略基準，也支援 inputs/weekly_strategy_draft.json。備選配對使用 inputs/pair_candidates_2026-W52.json。缺少草稿時預設停止。若核准沿用上週，可明確指定 --carry-forward，此時清除過期事件、舊曝險調整及舊備註，再按當週結果計算。四週命中率門檻只觸發一次相對降幅，例如 65% 乘以 0.9 為 58.5%。兩次連續停損且均符合洗盤條件才切換 ATR。全體已驗收 Z 值訊號的誤報筆數除以總驗收筆數超過 60% 時，門檻至少調至 2σ。缺值不算已驗收。
4. 使用 templates/weekly_report.html.j2 將覆盤、財報證偽、假說、配置及配對渲染成 HTML。檢查必要區塊、空白文字、未展開的模板與無效數值。
5. 預演結算與歸檔，確認將消費的鍵與下週基準。下列預演只寫獨立的 staging/WPIPE-*/ 和 logs/weekly_pipeline_history.jsonl，不寫正式 state/ 或 archive/。

```powershell
python scripts/run_weekly_pipeline.py --week-date 2026-12-20 --dry-run
```

6. 正式執行同一命令但移除 --dry-run。限台北當週日，參數日期不能改變系統時鐘。程序會重做前五關，鎖內再核對基準與佇列，歸檔舊週資料後才寫入 archive/weekly/20261220.html、latest.html 及下一週狀態。僅寫本機，程式不安裝排程、不推 Git、不連接部署服務。

每次執行有唯一 run_id，記錄階段耗時、失敗原因與成功時的摘要雜湊。週報管線另有排他鎖。歸檔的 rollover_manifest.json 列出新舊版本、週報 ID、時間、消費筆數與各鍵。已撤銷或已結算項目保留原狀。一般寫入錯誤會回復原檔。每份檔案分別原子替換，不能保證多檔同時可見。程序中斷若留下 state/.rollover.json，晨報會停止讀取。重跑相同日期的正式命令可按日誌完成原交接。請勿刪除日誌或手動改檔。若完成後再執行同週管線，舊週檢查會擋下重複換週。

### 單獨換週

已持有核定的最終基準、無需重新計分或產製週報時，才使用此入口。首次初始化也可使用。下列預演不寫入任何工作資料。正式命令移除 --dry-run，仍限新週開始前的週日。--force 僅在同一歸檔目錄已有資料時改存獨立版本，管線對應選項為 --force-rollover。兩者都不會覆蓋原歸檔、允許日期重疊或跳過佇列驗證。

```powershell
python scripts/rollover_week.py --new-anchor staging/weekly_anchor_2026W52.json --weekly-id WEEKLY-20261220 --dry-run
python tests/test_weekly_pipeline.py
```

### 既有週報定稿入口

沿用只依週六分數與核定基準交接的流程時，可使用以下命令。此入口不產製週報 HTML。

```powershell
python scripts/weekly_handoff.py --approved ..\approved-W52.json --scores post_mortem_runs\2026-12-18\scores.json --weekly-id WEEKLY-2026-W51 --candidates ..\candidates.json
```

候選檔為陣列。每筆只含 pair、wins 與 trades，pair 使用週基準 active_pairs 的完整結構。先排除已結案的相同代號、相同兩腿及重複組合，再依歷史命中率、樣本數和代號排序。候選不足便留空並記入 notes。四週命中率低於 40% 時，對當次未套用覆盤的核定上限再乘 0.9。連續兩次停損洗盤時要求 ATR 停損。個別指標高誤報僅列為門檻檢討，調高全局門檻由核定基準決定。

換週前比對週六凍結的基準與異常。通過後將 OPEN 標為 CONSUMED，寫入週報 ID，歸檔，再啟用新基準及同 ID 空佇列。各檔以同目錄暫存檔及原子替換寫入。若中斷，重跑相同定稿命令以完成交接。日間流程遇到未完成的換版會停止。成功重跑不會清空新週異常。

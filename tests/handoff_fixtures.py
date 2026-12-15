"""Synthetic policy for offline tests only."""
from datetime import date, datetime, timedelta

from daily_audit import TPE
from handoff_io import week


def baseline(draft,plan,start=date(2026,12,14)):
    w = week(start)
    pairs = []
    for p in draft["tactical_v2"]["block4_relative_value_pairs"]:
        pairs.append(dict(pair_id=p["id"],long_ticker=p["long_leg"].split()[0],
                          short_ticker=p["short_leg"].split()[0],entry_ratio=p["entry_ratio"],
                          target_ratio=p["target_ratio"],stop_ratio=p["stop_ratio"],
                          planned_rr=p["reward_risk_ratio"],entry_basis="PULLBACK_10MA",
                          stop_mode="FIXED_LEVEL",max_position_pct=5))
    return dict(schema_version="2.0.0",week_id=w,anchor_id=f"ANC-{w}-v1",
                generated_at=datetime.combine(start-timedelta(days=1),datetime.min.time(),TPE).isoformat(),
                valid_from=str(start),valid_until=str(start+timedelta(days=4)),
                regime_policy=dict(regime_code="NEUTRAL_SELECTIVE",max_equity_exposure_pct=60,
                    target_weights_pct=dict(defensive_equity=20,quality_ai_hardware=20,
                                            cash_short_bond=40,commodities_intl=20),stance_note="Test"),
                hard_triggers=[dict(trigger_id="TRG-VIX",metric="VIX",operator="GTE",threshold=30,
                                    action_directive="Reduce",severity="HARD_STOP")],
                active_pairs=pairs,
                event_switches=[dict(event_date=str(start+timedelta(days=2)),event_name=plan["event_matrix"]["event_name"],
                                     metric_scope="CORE_MOM",enable_payoff_matrix=True,linked_house_view_ids=["HV-B"])],
                house_view_watch=[dict(house_view_id="HV-"+v,theme="Test "+v,
                                       falsification_rule="check "+v,current_status="INTACT") for v in ("A","B")],
                post_mortem_overrides=dict(exposure_cap_adj_pct=0,zscore_alert_threshold=1.5,
                                           pair_stop_atr_mult=1,notes=[]))

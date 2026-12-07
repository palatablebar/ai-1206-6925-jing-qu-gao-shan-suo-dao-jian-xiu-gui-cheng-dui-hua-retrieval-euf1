import unittest
from decimal import Decimal

from cableway_ops_rag.lift_measure_checklist import (
    MeasurementChecklistBuilder,
    MeasurementReading,
    canonical_unit,
    convert_value,
    extract_limits,
    resolve_active_readings,
    split_sentences,
)
from cableway_ops_rag.lift_measure_checklist.excerpts import build_excerpt
from cableway_ops_rag.lift_measure_checklist.limits import canonical_metric

GRIP_BODY = (
    "拆解T826脱挂抱索器前须先释放液压卸载缸残压。"
    "逐片检查碟形弹簧片内缘微裂纹与自由高度衰减，单组高度偏差超过0.4mm必须整组成对更换。"
    "复装后以185N·m扭矩十字交叉紧固主压紧螺母，并在抱索力测试台实测静抱索力不低于28.5kN。"
)
JAW_BODY = (
    "使用塞尺测量T826抱索器活动钳口与防滑块配合间隙，标准间隙为0.6mm至1.2mm，超过1.5mm立即更换耐磨衬套。"
    "导向滚轮加注-40℃合成低温锂基脂，转动阻力应均匀无卡滞。"
)
ROPE_BODY = (
    "沿一个捻距长度核查直径42mm运载索外层断丝数量，同一股内连续断丝达3根或单捻距总断丝超6根须停线复核。"
    "实测绳径相对公称直径减缩超过6%或编接头滑移量超8mm时，禁止投入载客运行。"
)
BRAKE_BODY = (
    "液压站蓄能器氮气预充压力维持在9.5MPa至10.5MPa，高速制动器闸瓦与制动盘单侧间隙控制在0.8mm。"
    "标定空载与满载减速度应在0.65m/s^2至1.10m/s^2区间，禁止在未挂锁牌前短接安全回路。"
)
WIND_BODY = "瞬时风速持续超过18m/s或支架脱索开关RPD触发覆冰告警时，须由安全总监下达清线停运指令并启动辅驱低速回站。"


class TestLimitExtraction(unittest.TestCase):
    def test_trailing_shutdown_bounds_in_second_half_are_not_lost(self) -> None:
        limits = extract_limits("CW-ROPE-201", ROPE_BODY, split_sentences and __import__("re").compile(r"[。；;\n]+"))
        by_metric = {item.metric_key: item for item in limits}
        # All four bounds appear across the two sentences, including the second one.
        self.assertIn("BROKEN_WIRE_PER_STRAND", by_metric)
        self.assertIn("BROKEN_WIRE_TOTAL", by_metric)
        self.assertIn("ROPE_DIAMETER_SHRINK", by_metric)
        self.assertIn("SPLICE_SLIP", by_metric)
        self.assertEqual(by_metric["BROKEN_WIRE_TOTAL"].upper, Decimal("6"))
        self.assertEqual(by_metric["SPLICE_SLIP"].upper, Decimal("8"))
        self.assertTrue(all(item.kind == "STOP_CONDITION" for item in by_metric.values()))

    def test_speed_unit_not_truncated_to_metres(self) -> None:
        import re

        limits = extract_limits("CW-EMERG-401", WIND_BODY, re.compile(r"[。；;\n]+"))
        self.assertEqual(len(limits), 1)
        self.assertEqual(limits[0].metric_key, "WIND_SPEED")
        self.assertEqual(limits[0].upper, Decimal("18"))
        self.assertEqual(canonical_unit(limits[0].unit)[1], "m/s")

    def test_mixed_direction_alternatives_keep_their_own_direction(self) -> None:
        import re

        body = "单边偏磨差超3mm或衬垫厚度低于8mm时须报修更换。"
        limits = extract_limits("CW-SHEAVE-501", body, re.compile(r"[。；;\n]+"))
        by_metric = {item.metric_key: item for item in limits}
        # "超3mm" is an upper bound; "低于8mm" is a lower bound, in the same sentence.
        self.assertEqual(by_metric["PAD_ECCENTRIC_WEAR"].upper, Decimal("3"))
        self.assertIsNone(by_metric["PAD_ECCENTRIC_WEAR"].lower)
        self.assertEqual(by_metric["PAD_REMAIN_THICKNESS"].lower, Decimal("8"))
        self.assertIsNone(by_metric["PAD_REMAIN_THICKNESS"].upper)

    def test_elided_subject_inherits_nearest_metric(self) -> None:
        import re

        limits = extract_limits("CW-GRIP-102", JAW_BODY, re.compile(r"[。；;\n]+"))
        jaw = [item for item in limits if item.metric_key == "JAW_GAP"]
        self.assertEqual(len(jaw), 2)
        kinds = {item.kind for item in jaw}
        self.assertEqual(kinds, {"OPERATING_RANGE", "STOP_CONDITION"})
        stop = next(item for item in jaw if item.kind == "STOP_CONDITION")
        self.assertEqual(stop.upper, Decimal("1.5"))
        self.assertIn("超过1.5mm", stop.bound_text)
        self.assertEqual(stop.source_sentence, JAW_BODY.split("。")[0])

    def test_canonical_metric_alias_resolution(self) -> None:
        self.assertEqual(canonical_metric("静抱索力"), "GRIP_STATIC_FORCE")
        self.assertEqual(canonical_metric("活动钳口与防滑块配合间隙"), "JAW_GAP")


class TestExcerptCoverage(unittest.TestCase):
    def test_short_excerpt_keeps_trailing_shutdown_sentence(self) -> None:
        import re

        limits = extract_limits("CW-ROPE-201", ROPE_BODY, re.compile(r"[。；;\n]+"))
        # A tiny budget forces the optional context sentence out, but the bound
        # sentences must survive regardless.
        excerpt = build_excerpt(ROPE_BODY, limits, char_budget=40)
        self.assertTrue(excerpt.shutdown_condition_included)
        self.assertIn("须停线复核", excerpt.text)
        self.assertIn("禁止投入载客运行", excerpt.text)
        self.assertIn("沿一个捻距长度核查", excerpt.text)

    def test_excerpt_flags_distinguish_truncation_from_bound_loss(self) -> None:
        import re

        body = BRAKE_BODY + "测试完成后须填写液压站标定记录并存档备查。"
        limits = extract_limits("CW-BRAKE-301", body, re.compile(r"[。；;\n]+"))
        # The trailing record-keeping sentence carries no bound, so a 60-char
        # budget should drop it while keeping both bound-bearing sentences.
        excerpt = build_excerpt(body, limits, char_budget=60)
        self.assertTrue(excerpt.safety_limit_included)
        self.assertIn("9.5MPa至10.5MPa", excerpt.text)
        self.assertIn("0.65m/s^2至1.10m/s^2", excerpt.text)
        self.assertTrue(excerpt.truncated)
        self.assertGreater(excerpt.omitted_sentence_count, 0)
        self.assertNotIn("标定记录", excerpt.text)


class TestExactUnitConversion(unittest.TestCase):
    def test_kmh_to_ms_is_exact_at_boundary(self) -> None:
        value = convert_value(Decimal("64.8"), "km/h", "m/s")
        self.assertEqual(value, Decimal("18"))

    def test_incompatible_dimensions_rejected(self) -> None:
        with self.assertRaises(ValueError):
            convert_value(Decimal("1"), "MPa", "mm")


class TestChecklistJoin(unittest.TestCase):
    def setUp(self) -> None:
        self.builder = MeasurementChecklistBuilder()
        self.clauses = [
            {"clause_id": "CW-GRIP-101", "title": "碟形弹簧预紧", "body": GRIP_BODY},
            {"clause_id": "CW-GRIP-102", "title": "钳口间隙", "body": JAW_BODY},
            {"clause_id": "CW-ROPE-201", "title": "钢丝绳断丝", "body": ROPE_BODY},
            {"clause_id": "CW-BRAKE-301", "title": "液压制动", "body": BRAKE_BODY},
            {"clause_id": "CW-EMERG-401", "title": "大风覆冰", "body": WIND_BODY},
        ]

    def test_single_checklist_pairs_excerpt_and_alarm(self) -> None:
        report = self.builder.build(
            self.clauses,
            [
                MeasurementReading("R1", "CW-GRIP-101", "GRIP_STATIC_FORCE", Decimal("28.4"), "kN"),
                MeasurementReading("R2", "CW-GRIP-102", "JAW_GAP", Decimal("1.48"), "mm"),
            ],
            "SOP-R2",
        )
        rows = {row.clause_id: row for row in report.rows}
        self.assertTrue(rows["CW-GRIP-101"].alarm)
        self.assertIn("低于下限 28.5kN", rows["CW-GRIP-101"].alarm_reasons[0])
        self.assertTrue(rows["CW-GRIP-102"].alarm)
        self.assertTrue(rows["CW-GRIP-101"].shutdown_condition_included)
        self.assertFalse(rows["CW-ROPE-201"].alarm)
        self.assertEqual(report.alarm_clause_ids, ("CW-GRIP-101", "CW-GRIP-102"))
        self.assertEqual(report.status_code, "ALARM")

    def test_boundary_value_does_not_alarm_after_conversion(self) -> None:
        report = self.builder.build(
            self.clauses,
            [MeasurementReading("W1", "CW-EMERG-401", "WIND_SPEED", Decimal("64.8"), "km/h")],
            "SOP-R2",
        )
        row = next(row for row in report.rows if row.clause_id == "CW-EMERG-401")
        self.assertFalse(row.alarm)
        self.assertEqual(row.checks[0].canonical_value, Decimal("18"))
        self.assertEqual(report.status_code, "CLEAR")

    def test_converted_value_just_over_boundary_alarms(self) -> None:
        report = self.builder.build(
            self.clauses,
            [MeasurementReading("W2", "CW-EMERG-401", "WIND_SPEED", Decimal("65.0"), "km/h")],
            "SOP-R2",
        )
        row = next(row for row in report.rows if row.clause_id == "CW-EMERG-401")
        self.assertTrue(row.alarm)

    def test_corrected_reading_retires_old_alarm(self) -> None:
        readings = [
            MeasurementReading("R1", "CW-GRIP-101", "GRIP_STATIC_FORCE", Decimal("28.2"), "kN", slot_id="grip_force", turn_index=1),
            MeasurementReading("R1c", "CW-GRIP-101", "GRIP_STATIC_FORCE", Decimal("28.9"), "kN", slot_id="grip_force", turn_index=2),
        ]
        report = self.builder.build(self.clauses, readings, "SOP-R2")
        row = next(row for row in report.rows if row.clause_id == "CW-GRIP-101")
        self.assertFalse(row.alarm)
        self.assertEqual([check.reading_id for check in row.checks], ["R1c"])
        self.assertEqual([r.reading_id for r in report.superseded_readings], ["R1"])
        self.assertEqual(report.status_code, "CLEAR")

    def test_explicit_correction_chain_retires_all_prior_values(self) -> None:
        readings = [
            MeasurementReading("A", "CW-GRIP-102", "JAW_GAP", Decimal("1.6"), "mm"),
            MeasurementReading("B", "CW-GRIP-102", "JAW_GAP", Decimal("1.7"), "mm", supersedes_reading_id="A"),
            MeasurementReading("C", "CW-GRIP-102", "JAW_GAP", Decimal("0.9"), "mm", supersedes_reading_id="B"),
        ]
        active, retired = resolve_active_readings(readings)
        self.assertEqual([r.reading_id for r in active], ["C"])
        self.assertEqual([r.reading_id for r in retired], ["A", "B"])
        report = self.builder.build(self.clauses, readings, "SOP-R2")
        row = next(row for row in report.rows if row.clause_id == "CW-GRIP-102")
        self.assertFalse(row.alarm)
        self.assertEqual([check.reading_id for check in row.checks], ["C"])

    def test_ambiguous_metric_across_clauses_is_surfaced(self) -> None:
        clauses = [
            {"clause_id": "A1", "title": "a", "body": "瞬时风速持续超过18m/s。"},
            {"clause_id": "A2", "title": "b", "body": "瞬时风速超过20m/s。"},
        ]
        report = self.builder.build(
            clauses,
            [MeasurementReading("W", "", "WIND_SPEED", Decimal("17"), "m/s")],
            "ED",
        )
        self.assertEqual(len(report.ambiguous_readings), 1)
        self.assertEqual([row.clause_id for row in report.rows], ["A1", "A2"])
        for row in report.rows:
            self.assertEqual(row.checks[0].candidate_clause_ids, ("A1", "A2"))
            self.assertFalse(row.checks[0].alarm)

    def test_unit_mismatch_is_reported_not_silently_ignored(self) -> None:
        report = self.builder.build(
            self.clauses,
            [MeasurementReading("U1", "CW-GRIP-101", "GRIP_STATIC_FORCE", Decimal("30"), "mm")],
            "SOP-R2",
        )
        row = next(row for row in report.rows if row.clause_id == "CW-GRIP-101")
        self.assertEqual(row.checks[0].status, "UNIT_MISMATCH")
        self.assertFalse(row.alarm)
        self.assertEqual(report.status_code, "CLEAR")

    def test_nominal_target_without_tolerance_never_alarms(self) -> None:
        report = self.builder.build(
            self.clauses,
            [MeasurementReading("B1", "CW-BRAKE-301", "BRAKE_PAD_GAP", Decimal("1.4"), "mm")],
            "SOP-R2",
        )
        row = next(row for row in report.rows if row.clause_id == "CW-BRAKE-301")
        self.assertEqual(row.checks[0].status, "WITHIN_LIMIT")
        self.assertFalse(row.alarm)

    def test_metric_without_limit_is_surfaced_for_manual_review(self) -> None:
        report = self.builder.build(
            self.clauses,
            [MeasurementReading("X1", "CW-GRIP-101", "ACCUMULATOR_PRESSURE", Decimal("9.6"), "MPa")],
            "SOP-R2",
        )
        row = next(row for row in report.rows if row.clause_id == "CW-GRIP-101")
        self.assertEqual(row.checks[0].status, "NO_LIMIT_FOR_METRIC")
        self.assertFalse(row.alarm)

    def test_json_shape_is_json_serialisable(self) -> None:
        import json

        report = self.builder.build(
            self.clauses,
            [
                {
                    "reading_id": "J1",
                    "clause_id": "CW-GRIP-101",
                    "metric_key": "GRIP_STATIC_FORCE",
                    "value": "28.47",
                    "unit": "kN",
                }
            ],
            "SOP-R2",
        )
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn('"measured_value": "28.47"', json.dumps(report.to_dict()["rows"][0]["checks"][0], ensure_ascii=False))
        self.assertIn("CW-GRIP-101", payload)


if __name__ == "__main__":
    unittest.main()

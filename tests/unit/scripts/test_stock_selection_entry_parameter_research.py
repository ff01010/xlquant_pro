from scripts.run_stock_selection_entry_parameter_research import _VARIANTS


def test_retest_variants_define_complete_trigger_parameters() -> None:
  retest_variants = [variant for variant in _VARIANTS if variant.family == "retest"]

  assert retest_variants
  for variant in retest_variants:
    assert variant.entry_basis in {"next_open", "same_close_proxy"}
    assert isinstance(variant.retest_days, int)
    assert variant.touch_upper is not None
    assert variant.close_floor is not None

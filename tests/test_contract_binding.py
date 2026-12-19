"""`ContractLoaderBinding`: the legacy loader surface over a ported loader (Stage 6 P2, #1367)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from cellpy.readers.instruments.arbin_sql_h5 import ArbinSqlH5Loader
from cellpy.readers.instruments.binding import (
    DEFAULT_RAW_LIMITS,
    ContractLoaderBinding,
    is_ported,
)

SOURCE = Path("testdata/data/20200624_test001_cc_01.h5")


class _Minimal:
    """A ported loader with only the contract's class attributes."""

    name = "minimal"
    instrument = "test"
    supported_suffixes = (".x",)

    def can_load(self, source):
        return True

    def load(self, source, **kwargs):
        return ()


@pytest.mark.essential
def test_is_ported_follows_the_loader_attribute():
    import types

    from cellpy.readers.instruments import arbin_sql_h5

    assert is_ported(arbin_sql_h5)
    assert not is_ported(types.SimpleNamespace(DataLoader=object))


@pytest.mark.essential
def test_binding_keeps_passthrough_when_the_loader_offers_it():
    assert ContractLoaderBinding(ArbinSqlH5Loader).loader.keep_passthrough is True
    assert isinstance(ContractLoaderBinding(_Minimal).loader, _Minimal)


@pytest.mark.essential
def test_raw_limits_fall_back_to_the_default():
    assert ContractLoaderBinding(_Minimal).get_raw_limits() == DEFAULT_RAW_LIMITS
    limits = ContractLoaderBinding(ArbinSqlH5Loader).get_raw_limits()
    assert limits["stable_charge_hard"] == 0.001


@pytest.mark.essential
def test_unknown_attributes_come_from_the_loader():
    binding = ContractLoaderBinding(ArbinSqlH5Loader)
    assert binding.instrument_name == "arbin_sql_h5"
    assert binding.supported_suffixes == (".h5",)
    with pytest.raises(AttributeError):
        _ = binding.no_such_attribute


@pytest.mark.essential
def test_read_returns_results_and_shells():
    binding = ContractLoaderBinding(ArbinSqlH5Loader)
    results, shells = binding.read(SOURCE)
    assert len(results) == len(shells) == 1
    shell = shells[0]
    assert len(shell.raw) == results[0].raw.height
    assert shell.meta_test_dependent.test_ID == 1
    assert shell.meta_common.mass == pytest.approx(0.01)
    assert shell.raw_data_files[0].name == SOURCE.name


@pytest.mark.essential
def test_pre_processor_hook_is_ignored_with_a_warning(caplog):
    binding = ContractLoaderBinding(ArbinSqlH5Loader)
    with caplog.at_level(logging.WARNING, logger="cellpy"):
        binding.read(SOURCE, pre_processor_hook=lambda frame: frame)
    assert "pre_processor_hook" in caplog.text


@pytest.mark.essential
def test_loader_executor_returns_the_first_shell():
    shell = ContractLoaderBinding(ArbinSqlH5Loader).loader_executor(SOURCE)
    assert shell.raw is not None and len(shell.raw)

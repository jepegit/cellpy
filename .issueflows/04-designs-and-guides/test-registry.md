# Test registry

Living index of notable tests for the optional **essential tests** paradigm
(see [essential-tests.md](./essential-tests.md)). Seeded once by issue-flow;
**never overwritten** on `issue-flow update` — agents and humans grow the table.

When `[issueflow].essential_tests` is true, `/iflow-close` / `/iflow-build`
(per `essential_review`) should add or update rows for tests **touched by the
current issue**. `/iflow-doctor` may audit the whole suite against this table.

| Test (node id or path::name) | Essential? | Always? | Code under test | Issue | Notes / demote? |
| --- | --- | --- | --- | --- | --- |
| tests/test_plot_image_bytes.py::test_write_image_returns_bytes | yes | yes | plotting.figures.write_image | #818 | monkeypatch to_image |
| tests/test_plot_image_bytes.py::test_write_image_missing_kaleido | yes | yes | plotting.figures.write_image | #818 | OptionalDependencyError |
| tests/test_plot_image_bytes.py::test_collection_to_image_uses_plot | yes | yes | Collection.to_image | #818 | |
| tests/test_collect.py::test_batch_collector_to_image | yes | yes | collect.collector.BatchCollector.to_image | #926 | proxies Collection.to_image |
| tests/test_collect.py::test_batch_collector_save_figure_writes_a_file | yes | yes | collect.collector.BatchCollector.save_figure | #926 | suffix defaults to .png |
| tests/test_collect.py::test_save_help_says_data_only_and_names_the_figure_api | yes | yes | Collection.save / BatchCollector.save docstrings | #926 | `.save?` must name the figure API |
| tests/test_collect.py::test_group_it_averages_multi_when_mixed_with_singleton | yes | yes | collect.summary group_it mixed | #816 | multi avg + singleton long |
| tests/test_collect.py::test_summary_collector_accepts_a_named_family | yes | yes | collect.collector.summary_collector family= | #927 | same frame as family.summary_options |
| tests/test_collect.py::test_summary_collector_y_is_an_alias_for_family | yes | yes | collect.collector.summary_collector y= | #927 | summary_plot name parity |
| tests/test_collect.py::test_summary_collector_rejects_an_unknown_family | yes | yes | collect.collector._family_options | #927 | get_family ValueError |
| tests/test_collect.py::test_explicit_columns_win_over_the_family | yes | yes | collect.collector.summary_collector | #927 | precedence |
| tests/test_collect.py::test_a_family_needs_a_cell_to_resolve_its_columns | yes | yes | collect.collector._summary_headers | #927 | header-bound families |
| tests/test_collect.py::test_collector_help_names_the_common_kwargs | yes | yes | collect.collector signatures/docstrings | #924 | Jupyter Shift-Tab contract |
| tests/test_cellpy.py::test_get_h5_instrument_skips_native_autopick | yes | yes | cellreader.get auto_pick vs instrument | #819 | monkeypatch load/from_raw routing |
| tests/test_collected_app_hooks.py::test_pretty_facet_annotation_cycles_and_cells | yes | yes | plotting.collected._pretty_facet_annotation | #820 | unit helper |
| tests/test_collected_app_hooks.py::test_cycles_per_cell_facet_strips_are_pretty | yes | yes | plotting.collected collected_plot per_cell | #820 | no cell= strip |
| tests/test_collected_app_hooks.py::test_cycles_per_cycle_facet_strips_are_pretty | yes | yes | plotting.collected collected_plot per_cycle | #820 | Cycle N strips |
| tests/test_collected_summary_axes.py::test_spread_share_y_true_matches_axes | yes | yes | plotting.collected summary spread + share_y | #817 | Group avg + Spread |
| tests/test_collected_summary_groups.py::test_summary_collector_spread_plot_keeps_custom_group_labels | yes | yes | summary_collector.plot spread + custom_group_labels | #948 | issue snippet; Collection-only test was not enough |
| tests/test_collected_summary_axes.py::test_spread_mean_traces_have_hovertemplate | yes | yes | plotting.collected.spread_plot hover | #875 | mean hover + bounds skip |
| tests/test_collected_summary_axes.py::test_spread_default_independent_y_axes | yes | yes | plotting.collected summary spread default | #817 | |
| tests/test_collected_summary_axes.py::test_spread_y_ranges_forces_independent_when_share_y_true | yes | yes | plotting.collected spread y_ranges | #817 | no re-link over limits |
| tests/test_collected_summary_axes.py::test_collected_plot_spread_share_y | yes | yes | plotting.collected collected_plot spread | #817 | public entry |
| tests/test_collected_ica_direction.py::test_select_direction_both_leaves_frame_unchanged | yes | yes | plotting.collected._select_direction | #821 | both = no filter |
| tests/test_collected_ica_direction.py::test_ica_line_direction_charge_filters_half_cycles | yes | yes | plotting.collected ica_plotter line | #821 | |
| tests/test_collected_ica_direction.py::test_ica_line_direction_discharge_differs_from_charge | yes | yes | plotting.collected ica_plotter line | #821 | |
| tests/test_collected_ica_direction.py::test_ica_line_direction_both_overlays_without_coerce | yes | yes | plotting.collected ica both line_dash | #821 | |
| tests/test_collected_ica_direction.py::test_ica_invalid_direction_warns_and_coerces | yes | yes | plotting.collected ica_plotter warn | #821 | |
| tests/test_collected_ica_direction.py::test_collected_plot_ica_per_cell_honours_direction | yes | yes | plotting.collected collected_plot ica | #821 | public entry |
| tests/test_collected_ica_direction.py::test_collected_plot_ica_per_cycle_both_uses_cell_legend_labels | yes | yes | plotting.labels.legend_replacer + collected per_cycle both | #983 | group numbers must not appear |
| tests/test_plotting_package.py::test_legend_replacer_three_part_name_is_the_cell | yes | yes | plotting.labels.legend_replacer | #983 | px `group, direction, subgroup`; direction kept on meta |
| tests/test_plotting_package.py::test_legend_replacer_three_part_direction_at_end | yes | yes | plotting.labels.legend_replacer | #983 | direction token last |
| tests/test_plotting_package.py::test_legend_replacer_three_part_ignores_group_legends | yes | yes | plotting.labels.legend_replacer | #983 | mute by cell when split |
| tests/test_resolve_collected_layout_kind.py (module) | yes | yes | plotting.collected.resolve_collected_layout_kind | #874 | validate + film alias |
| tests/test_collected_cycle_colorbar.py (module) | yes | yes | plotting.collected.sequence_plotter fig_pr_cell | #928 | collected cycle legend vs colorbar |
| tests/test_batch_v3_runner.py::test_auto_uses_existing_cellpy_without_raw | yes | yes | batch.runner._get_kwargs AUTO | #825 | prefer local .cellpy |
| tests/test_batch_v3_runner.py::test_auto_falls_back_to_raw_when_cellpy_missing | yes | yes | batch.runner._get_kwargs AUTO | #825 | |
| tests/test_batch_v3_runner.py::test_newest_passes_both_paths | yes | yes | batch.runner._get_kwargs NEWEST | #825 | freshness check |
| tests/test_batch_v3_runner.py::test_recalc_remakes_steps_and_summary | yes | yes | batch.runner.load_cell recalc | #825 | force_recalc |
| tests/test_batch_v3_runner.py::test_no_recalc_skips_remake | yes | yes | batch.runner.load_cell | #825 | |
| tests/test_batch_v3.py::test_journal_missing_version_is_version_one | yes | yes | batch.journal.read_journal | #1000 | missing version → 1 |
| tests/test_batch_v3.py::test_journal_newer_version_warns_and_still_loads | yes | yes | batch.journal.read_journal | #1000 | future version warns |
| tests/test_batch.py::test_persist_skips_rewrite_when_loaded_from_cellpy | yes | yes | batch.facade._persist_cells | #825 | skip redundant save |
| tests/test_batch.py::test_persist_rewrites_when_loaded_from_raw | yes | yes | batch.facade._persist_cells | #825 | |
| tests/test_batch.py::test_export_project_writes_cells_and_relative_journal | yes | yes | batch.facade.Batch.export_project | #878 | relative posix journal paths |
| tests/test_batch.py::test_export_project_force_rewrites_existing_cellpy | yes | yes | batch.facade._persist_cells force_rewrite | #878 | export overwrites |
| tests/test_batch.py::test_export_project_raises_on_unloaded_cells | yes | yes | batch.facade.Batch.export_project | #878 | fail fast |
| tests/test_batch.py::test_group_labels_from_raw_keeps_text_and_drops_numbers | yes | yes | batch._dbengine.group_labels_from_raw | #982 | db group text → group_label |
| tests/test_batch.py::test_fix_groups_renumbers_text_but_labels_keep_the_names | yes | yes | batch._dbengine.fix_groups | #982 | numbering vs labels |
| tests/test_cli_light_import.py::test_info_version_avoids_cellreader_import | yes | yes | cellpy.__init__ / cli / cli_api light path | #837 | subprocess; cellreader must stay out of sys.modules |
| tests/test_cli_light_import.py::test_setup_default_avoids_cellreader_and_optional_deps | yes | yes | cli_api.setup_config default light | #839 | no cellreader / lmfit |
| tests/test_cli_light_import.py::test_setup_check_imports_cellreader | yes | yes | cli_api.setup_config --check | #839 | opt-in check loads readers |
| tests/test_refresh_after_meta.py::test_refresh_after_mass_updates_gravimetric | yes | yes | CellpyCell.refresh_after / SUMMARY_META_DEPENDENCIES | #846 | mass → gravimetric rescale |
| tests/test_config_secrets.py::test_legacy_arbin_sql_credentials_are_not_in_the_file_dump | yes | yes | CellpyConfig.model_dump_for_file scrub | #849 | SQL_PWD/UID stripped |
| tests/test_config_secrets.py::test_instrument_credentials_in_a_user_toml_are_rejected | yes | yes | loader instrument credential reject | #849 | TOML load guard |
| tests/test_config.py::test_config_override_is_thread_isolated | yes | yes | config.session.override ContextVar | #850 | ThreadPoolExecutor isolation |
| tests/test_config.py::test_active_config_file_reports_project_toml | yes | yes | config.loader.active_config_file project_path | #853 | |
| tests/test_cellpy_cmd.py::test_info_configloc_reports_project_toml | yes | yes | cli_api._configloc project notice | #853 | |
| tests/test_cli_light_import.py::test_setup_deps_probes_optional_modules | yes | yes | cli_api.setup_config --deps | #839 | opt-in optional probe |
| tests/test_cli_light_import.py::test_importing_cli_ui_does_not_import_rich | yes | yes | cli_ui lazy rich import | #891 | subprocess; keeps cold start off rich |
| tests/test_cli_ui.py (whole file) | yes | yes | cli_ui.Reporter vocabulary | #891 | colour/symbol/level/stream decisions; injected streams |
| tests/test_cli_flags.py::test_global_flags_install_the_matching_level | yes | yes | cli.main root callback -> cli_ui.Level | #891 | parametrised over -q/--verbose |
| tests/test_cli_flags.py::test_quiet_still_answers_a_question | yes | yes | cli.info payload echo | #891 | --quiet must not silence `info` |
| tests/test_cli_flags.py::test_usage_errors_go_to_stderr | yes | yes | cli.run usage errors | #891 | stderr + exit 2, not stdout + 255 |
| tests/test_cli_flags.py::test_run_list_still_works_without_a_name | yes | yes | cli.run NAME optionality | #891 | guards `run --list` against a required NAME |
| tests/test_cli_surface.py::test_the_global_options_are_unchanged | yes | yes | root CLI options | #891 | snapshot now covers root params |
| tests/test_cli_info.py::test_a_failing_check_exits_non_zero | yes | yes | cli_api._check / cli.info exit code | #891 | --check was always exit 0 |
| tests/test_cli_setup_output.py (module) | yes | yes | cli_api.setup_config / cli_api._ui / cli.pull / cli.edit | #891 | no parameter dump, real --silent, usage exit 2 |
| tests/test_cellpy_cmd.py::test_cli_setup | yes | yes | cli.setup dry-run reporting | #891 #960 | toml+env only; no legacy .conf |
| tests/test_cellpy_cmd.py::test_cli_setup_creates_dirs_and_files | yes | yes | cli.setup writes cellpy.toml | #960 | no new .conf; toml + env + dirs |
| tests/test_cellpy_cmd.py::test_cli_setup_rerun_creates_missing_raw | yes | yes | cli_api.setup_config re-run mkdir | #1037 | existing toml used to skip _update_paths |
| tests/test_cellpy_cmd.py::test_cli_setup_does_not_mkdir_remote_raw | yes | yes | cli_api._join_under_home / _create_dir | #1037 | sftp URI must not become a local path |
| tests/test_cellpy_cmd.py::test_cli_setup_interactive_existing_config_uses_instrumentdir | yes | yes | cli_api._update_paths instrumentdir | #1037 | instrumentsdir typo crashed setup -i |
| tests/test_cli_info.py::test_check_does_not_shout_or_draw_banners | yes | yes | cli_api._check rendering | #891 | no ===/---/!!!! |
| tests/test_cli_info.py::test_check_keeps_the_probe_narration_for_verbose | yes | yes | cli_api._debug gating | #891 | diagnostics only under --verbose |
| tests/test_cli_info.py::test_quiet_reports_only_what_is_broken | yes | yes | check rendering under --quiet | #891 | failures survive quiet |
| tests/test_cli_info.py::test_a_local_path_in_a_remote_capable_setting_is_still_checked | yes | yes | cli_api._check_config_file OTHERPATHS | #891 | local value in a remote-capable setting |
| tests/test_cli_api.py::test_show_info_is_quiet_by_default | yes | yes | cli_api._ui / _silent binding | #891 | library prints nothing without echo |
| tests/test_cellpy_cmd.py::test_info_check | yes | yes | cli info --check exit code | #891 | exit code must match the printed verdict |
| tests/test_cellpy_file_v9.py::test_v9_parquet_members_use_zstd | yes | yes | v9._frame_to_parquet_bytes | #912 | new writes are zstd + ZIP_STORED |
| tests/test_cellpy_file_v9.py::test_v9_loads_snappy_parquet_members | yes | yes | v9.load / _read_parquet_member | #912 | #898-era snappy members still load |
| tests/test_cellpy_file_v9.py::test_failed_resave_keeps_the_old_file | yes | yes | cellpy_file.atomic.atomic_write / v9.save / CellpyCell.save | #845 | data-loss guard: interrupted re-save must not destroy the old file |
| tests/test_cellpy_file_v9.py::test_failed_first_save_leaves_no_file | yes | yes | cellpy_file.atomic.atomic_write / v9.save | #845 | no half-written archive on a fresh path |
| tests/test_ica_plot_prepare.py::test_ica_dva_plotly_both_direction_dash_differs | yes | yes | plotting.backends.plotly._render_ica_dva | #862 | charge solid / discharge dot |
| tests/test_ica_plot_prepare.py::test_ica_dva_plotly_single_direction_stays_solid | yes | yes | plotting.backends.plotly._render_ica_dva | #862 | single direction stays solid |
| tests/test_ica_plot_prepare.py::test_ica_dva_matplotlib_both_direction_linestyle_differs | yes | yes | plotting.backends.mpl._render_ica_dva | #862 | "-" / ":" linestyle |
| tests/test_collect_dva.py::test_dva_collector_uses_the_specced_frame | yes | yes | collect.dva.collect_dva | #863 | specced frame cols |
| tests/test_collect_dva.py::test_collect_dva_returns_a_dva_collection | yes | yes | collect.dva.collect_dva | #863 | kind="dva" |
| tests/test_collect_dva.py::test_collect_dva_forwards_capacity_resolution_not_voltage_resolution | yes | yes | collect.dva.collect_dva / ica.dvdq | #863 | resolution-knob guard |
| tests/test_collect_dva.py::test_dva_collection_plot_uses_the_dva_family_not_cycles | yes | yes | collect.collection.Collection._FAMILY | #863 | family wiring guard |
| tests/test_collect_dva.py::test_dva_collector_fig_pr_cycle | yes | yes | plotting.collected.dva_plotter | #863 | per-cycle layout |
| tests/test_cellpy_file_v9.py::test_incomplete_archive_is_rejected_before_replace | yes | yes | v9._verify_members | #845 | missing zip member never replaces a good file |
| tests/test_cellpy_file_v9.py::test_failed_hdf5_resave_keeps_the_old_file | no | no | cellpy_file.write.save (v8/HDF5) | #845 | same guard for the legacy writer; unmarked to keep Tier 1 fast |
| tests/test_config.py::test_active_config_file_prefers_toml | yes | yes | config.loader.active_config_file | #851 | "which config am I using" must stay honest |
| tests/test_config.py::test_active_config_file_falls_back_to_legacy | yes | yes | config.loader.active_config_file | #851 | legacy-only setups unchanged |
| tests/test_config.py::test_active_config_file_flags_shadowed_legacy | yes | yes | config.loader.active_config_file | #851 | migrated user: .conf on disk but ignored |
| tests/test_config.py::test_active_config_file_agrees_with_load_config | no | yes | config.loader.active_config_file / load_config | #851 | anti-drift: helper and loader pick the same file |
| tests/test_cellpy_cmd.py::test_info_configloc_reports_the_toml | yes | yes | cli_api._configloc | #851 | CLI reports the winning file |
| tests/test_cellpy_cmd.py::test_info_configloc_flags_shadowed_legacy_file | yes | yes | cli_api._configloc | #851 | never point at the dead .conf |
| tests/test_batch_progress.py::test_run_emits_cell_start_parse_done | yes | yes | batch.runner emit + on_progress | #916 | event bus + 3-arg callback |
| tests/test_batch_progress.py::test_on_progress_still_wins_with_event_hook | yes | yes | batch.runner on_progress | #916 | BC: 3-arg hook still fires |
| tests/test_batch_progress.py::test_tqdm_display_disable_tracks_cells | yes | yes | batch.progress.TqdmBatchProgress | #916 | overall n without TTY |
| tests/test_batch_v3_runner.py::test_cellstore_remove_drops_label_unload_keeps_it | yes | yes | batch.store.CellStore.remove / unload | #952 | unload cache-only; remove drops key |
| tests/test_batch_v3_facade.py::test_drop_loaded_cell_forgets_store_label | yes | yes | batch.facade.Batch.drop | #952 | ghost label after loaded drop |
| tests/test_batch_v3_facade.py::test_marked_bad_drop_on_loaded_batch_keeps_summaries_and_plot_usable | yes | yes | batch.facade.Batch.drop_cells_marked_bad | #950 | reported flow: marked-bad drop → combine_summaries + plot adapter |
| tests/test_batch_v3_facade.py::test_mark_as_bad_rejects_an_unknown_cell | yes | yes | batch.facade.Batch.mark_as_bad | #950 | unknown label raises instead of silent no-op |
| tests/test_batch_v3_runner.py::test_dispatch_lite_saves_raw_then_strips | yes | yes | batch.runner._dispatch_lite | #920 | process worker saves raw load |
| tests/test_batch_v3_runner.py::test_persist_skips_none_placeholder_from_processes | yes | yes | batch.facade._persist_cells / CellStore.is_loaded | #920 | None.save guard |
| tests/test_collected_summary_groups.py (module) | yes | yes | plotting.collected.summary_plotter / Collection.plot | #923 #947 | facet order, group labels, legend title, units |
| tests/test_collected_app_hooks.py::test_pretty_variable_label_strips_mode_suffix | yes | yes | plotting.collected._pretty_variable_label | #947 | units on default titles |
| tests/test_collected_app_hooks.py::test_pretty_variable_label_unknown_stays_unitless | yes | yes | plotting.collected._pretty_variable_label | #947 | unknown vars stay bare |
| tests/test_collected_summary_groups.py::test_spread_plot_legend_uses_custom_group_labels | yes | yes | plotting.collected.spread_plot | #947 | group_label in spread legend |
| tests/test_collected_summary_groups.py::test_spread_plot_facets_follow_the_collected_column_order | yes | yes | plotting.collected.spread_plot | #947 | categorical facet order |
| tests/test_collected_summary_groups.py::test_summary_collector_plot_uses_custom_group_labels_and_units | yes | yes | collect.collector.summary_collector + plot | #947 | issue snippet e2e |
| tests/test_collected_backend_alias.py (module) | yes | yes | plotting.collected.collected_plot backend alias | #925 | matplotlib -> seaborn, warn_once signature |
| tests/test_config_secrets.py::test_describe_env_file_names_a_missing_path | yes | yes | credentials.describe_env_file | #961 | missing env_file in UnderDefined |
| tests/test_config_secrets.py::test_describe_env_file_points_at_home_sibling | yes | yes | credentials.describe_env_file | #961 | home-named sibling hint |
| tests/test_config_secrets.py::test_credentials_from_env_mentions_missing_env_file | yes | yes | otherpath._credentials_from_env | #961 | OtherPath auth error names env_file |
| tests/test_config_secrets.py::test_loader_warns_when_env_file_is_missing | yes | yes | loader._collect_env_overrides | #961 | load-time warning |
| tests/test_batch_v3_runner.py::test_load_cell_fails_when_filefinder_found_nothing | yes | yes | batch.runner.load_cell | #962 | empty raw+cellpy is FAILED not empty LOADED |
| tests/test_batch_v3_runner.py::test_load_cell_reraises_missing_files_when_not_accepting | yes | yes | batch.runner.load_cell accept_errors | #962 | |
| tests/test_batch_v3_facade.py::test_load_warns_when_no_raw_files_were_found | yes | yes | batch.facade._finalize | #962 | batch.load warning + result.report |
| tests/test_batch_v3_facade.py::test_batch_public_methods_have_shift_tab_docs | yes | yes | batch.facade.Batch | #963 | Shift-Tab docstrings on b.plot etc. |
| tests/test_batch.py::test_batch_plot_docstring_lists_kwargs | yes | yes | batch.facade.Batch.plot / plotting.batch_summary | #1153 | every consumed kwarg named in the docstring |
| tests/test_no_sphinx_doc_roles.py::test_no_sphinx_doc_roles_in_cellpy_source | no | no | src/cellpy/**/*.py docstrings | #967 | docs chrome; not a merge-gate oracle |
| tests/test_ica_api.py::test_an_empty_frame_says_the_cycle_is_missing | yes | yes | ica._half_cycles_from_frame | #971 | empty DataFrame() is not a missing-column error |
| tests/test_collect.py::test_derivative_collector_skips_an_empty_cycle_frame | yes | yes | collect.ica._collect_derivative | #1152 | empty cell warns and is skipped; good cell stays |
| tests/test_collect.py::test_ica_collector_skips_an_empty_cycle_frame | yes | yes | collect.collector.ica_collector | #1203 | public call skips one empty cycle frame; cycles tuple and omitted |
| tests/test_collect.py::test_derivative_collector_is_quiet_when_every_cell_has_a_curve | yes | yes | collect.ica._collect_derivative | #1152 | no leave-out warning on a healthy batch |
| tests/test_collect.py::test_collect_ica_still_raises_on_a_schema_error | yes | yes | collect.ica._collect_derivative | #1152 | non-empty ValueError still aborts |
| tests/test_ica_api.py::test_an_empty_frame_with_curve_columns_says_the_cycle_is_missing | yes | yes | ica._half_cycles_from_frame | #971 | empty-with-columns |
| tests/test_ica_api.py::test_a_missing_cycle_on_a_cell_says_the_frame_is_empty | yes | yes | ica._resolve_source | #971 | CellpyCell + missing cycle |
| tests/test_from_cells.py::test_from_cells_rejects_values_that_are_not_cells | yes | yes | batch.facade.Batch.from_cells / _is_cell | #939 | issue repro: Path + int used to vanish silently |
| tests/test_from_cells.py::test_from_cells_error_points_a_path_at_cellpy_get | yes | yes | batch.facade._not_a_cell_message | #939 | rate_file() vs cellpy_file() trap named in the error |
| tests/test_from_cells.py::test_from_cells_validates_the_sequence_form_too | yes | yes | batch.facade.Batch.from_cells | #939 | list form goes through the same guard |
| tests/test_from_cells.py::test_from_cells_accepts_a_cell_that_has_no_data_yet | yes | yes | batch.facade._is_cell | #939 | anti-regression: `.data` property raises NoDataFound, so ask the type |
| tests/test_collect.py::test_collect_summaries_warns_about_cells_it_leaves_out | yes | yes | collect.summary.collect_summaries | #939 | narrowed collection names the dropped cells |
| tests/test_collect.py::test_collect_summaries_is_quiet_when_every_cell_contributes | yes | yes | collect.summary._warn_left_out | #939 | noise guard: healthy batch must not warn |
| tests/test_cli_api.py::test_create_project_with_no_input_creates_the_project_dir | yes | yes | cli_api._new project-dir branch | #990 | no_input must not read stdin (scriptable `cellpy new`) |
| tests/test_cli_api.py::test_list_templates_returns_the_templates_as_data | yes | yes | cli_api.list_templates | #991 | shape contract for non-CLI callers |
| tests/test_cli_api.py::test_the_template_listing_is_rendered_from_list_templates | yes | yes | cli_api._new list_ branch | #991 | printed listing cannot drift from the data |
| tests/test_doc_cross_references.py::test_every_see_reference_names_an_importable_target | yes | yes | src/cellpy/**/*.py docstring `See `…`` targets | #993 | guards the targets; test_no_sphinx_doc_roles guards the syntax |
| tests/test_doc_cross_references.py::test_the_thinnest_delegates_point_at_their_documentation | yes | yes | CellpyCell.get_cap / to_csv / to_excel | #993 | the three pointers carrying the most undocumented arguments |
| tests/test_batch_summary_ir.py::test_pick_optional_summary_prefers_then_falls_back | yes | yes | plotting.batch_summary._pick_optional_summary | #949 | |
| tests/test_batch_summary_ir.py::test_select_ir_falls_back_and_warns | yes | yes | plotting.batch_summary._select_ir_column | #949 | discharge missing → ir_charge |
| tests/test_batch_summary_ir.py::test_select_ir_warns_when_neither_column_exists | yes | yes | plotting.batch_summary._select_ir_column | #949 | |
| tests/test_batch_summary_ir.py::test_select_ir_false_is_silent | yes | yes | plotting.batch_summary._select_ir_column | #949 | ir=False must not warn |
| tests/test_batch_summary_ir.py::test_discharge_direction_uses_ir_discharge_when_present | yes | yes | plotting.batch_summary plotly title | #949 | skip if no plotly |
| tests/test_batch_summary_ir.py::test_discharge_direction_falls_back_to_ir_charge | yes | yes | plotting.batch_summary plotly fallback | #949 | skip if no plotly |
| tests/test_batch_summary_ir.py::test_ir_false_omits_the_panel_even_when_columns_exist | yes | yes | plotting.batch_summary ir=False | #949 | skip if no plotly |
| tests/test_batch_summary_ir.py::test_missing_ir_columns_warn_and_skip_the_panel | yes | yes | plotting.batch_summary missing IR | #949 | skip if no plotly |
| tests/test_batch_summary_ir.py::test_get_auto_summary_includes_ir_columns | yes | yes | cellpy.get auto_summary find_ir | #949 | |
| tests/test_batch_summary_ir.py::test_get_can_skip_ir_via_summary_kwargs | yes | yes | cellpy.get summary_kwargs find_ir=False | #949 | |
| tests/test_batch_summary_ir.py::test_batch_plot_from_get_loaded_cell_shows_ir | yes | yes | Batch.plot after get | #949 | skip if no plotly |
| tests/test_harmonize.py::test_per_cycle_is_the_target_and_is_untouched | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | PER_CYCLE silent |
| tests/test_harmonize.py::test_per_test_is_rebased_at_each_cycle_boundary | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | PER_TEST warns |
| tests/test_harmonize.py::test_per_step_accumulates_completed_steps_within_the_cycle | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | PER_STEP warns |
| tests/test_harmonize.py::test_per_cycle_capacity_is_the_cycle_last_value | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | summary last-datapoint invariant |
| tests/test_harmonize.py::test_per_test_already_cycle_cumulative_is_silent | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | identity PER_TEST no UserWarning |
| tests/test_harmonize.py::test_undeclared_column_with_a_forgotten_reset_is_rebased | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | undeclared column, guard rebases only the carried cycle, warns "N of M" |
| tests/test_harmonize.py::test_legit_first_sample_increment_is_left_alone_and_silent | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | I*dt first sample below CYCLE_START_RTOL untouched |
| tests/test_harmonize.py::test_guard_rebases_energy_columns_too | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | energies handled, untouched column not named |
| tests/test_harmonize.py::test_guard_without_a_cycle_column_is_a_silent_no_op | yes | yes | instruments.harmonize.normalize_reset_granularity | #989 | no cycle_num + nothing declared -> no-op |
| tests/test_harmonize.py::test_kit_check_rejects_a_cycle_that_does_not_start_at_zero | yes | yes | instruments.testing.check_reset_granularity | #989 | kit check 7 has teeth |
| tests/test_dependency_budget.py::test_matplotlib_and_ipykernel_left_the_required_set | yes | yes | pyproject required deps | #937 | pip extras |
| tests/test_dependency_budget.py::test_matplotlib_lives_in_the_plotting_mpl_extra | yes | yes | pyproject plotting-mpl extra | #937 | |
| tests/test_dependency_budget.py::test_ipykernel_lives_in_the_notebook_extra | yes | yes | pyproject notebook extra | #937 | |
| tests/test_dependency_budget.py::test_matplotlib_stays_in_the_dev_group | yes | yes | pyproject dev group | #937 | CI uv sync |
| tests/test_dependency_budget.py::test_require_matplotlib_names_the_extra | yes | yes | plotting.backends.mpl.require_matplotlib | #937 | OptionalDependencyError |
| tests/test_instrument_registering.py::test_require_mdb_export_names_mdbtools | yes | yes | arbin_res.require_mdb_export | #938 | OptionalDependencyError |
| tests/test_instrument_registering.py::test_require_mdb_export_ignores_windows_path | yes | yes | arbin_res.require_mdb_export | #938 | bundled exe path |
| tests/test_instrument_registering.py::test_list_instruments_shape_and_known_entry | yes | yes | data_structures.list_instruments | #938 | additive available/reason |
| tests/test_instrument_registering.py::test_list_instruments_is_quiet | yes | yes | data_structures.list_instruments | #786 | WARNING contract |
| tests/test_instrument_registering.py::test_list_instruments_includes_failed_sql_create | yes | yes | data_structures.list_instruments | #938 | import-fail row |
| tests/test_instrument_registering.py::test_list_instruments_marks_arbin_res_when_mdb_export_missing | yes | yes | data_structures.list_instruments | #938 | mdbtools probe |
| tests/test_incremental_update.py::test_overlap_reread_equals_full_load | yes | yes | CellpyCellCore.update_core_data (L6 oracle) | #778 | 3 cut points; full raw/steps/summary equality |
| tests/test_incremental_update.py::test_gap_append_on_boundary_equals_full_load | yes | yes | CellpyCellCore.update_core_data | #778 | step/cycle boundary cuts |
| tests/test_incremental_update.py::test_gap_append_mid_step_equals_full_load | yes | yes | cellpycore.merge.update_data | #778 | strict xfail → core#148 |
| tests/test_incremental_update.py::test_empty_tail_is_noop | yes | yes | CellpyCellCore.update_core_data | #778 | strict xfail → core#147 |
| tests/test_incremental_protocol.py::test_load_since_alone_matches_only_the_incremental_protocol | yes | yes | instruments.contract.SupportsIncrementalLoad | #779 | methods-only; not InstrumentLoader |
| tests/test_incremental_protocol.py::test_full_read_loader_is_not_incremental | yes | yes | instruments.contract.SupportsIncrementalLoad | #779 | GoodLoader omits load_since |
| tests/test_incremental_protocol.py::test_loader_can_match_both_protocols | yes | yes | instruments.contract.SupportsIncrementalLoad | #779 | optional second protocol |
| tests/test_incremental_protocol.py::test_marker_and_chunk_are_frozen | yes | yes | instruments.contract.LoadMarker | #779 | frozen dataclasses |
| tests/test_incremental_protocol.py::test_conformance_kit_ignores_a_missing_load_since | yes | yes | instruments.testing.check_loader | #779 | full-read kit unchanged |
| tests/test_load_since.py::test_only_the_four_cheap_partial_loaders_are_incremental | yes | yes | neware_txt / maccor_txt / arbin_res / arbin_sql load_since | #780 | protocol membership; others stay full-read |
| tests/test_load_since.py::test_last_cycle_start_finds_the_trailing_run | yes | yes | instruments.incremental.last_cycle_start | #780 | rewind helper |
| tests/test_load_since.py::test_neware_load_since_none_equals_full_harmonized_read | yes | yes | TxtLoader._load_since_rows | #780 | chunk == harmonize(parse()) |
| tests/test_load_since.py::test_neware_load_since_marker_rereads_from_last_cycle_start | yes | yes | TxtLoader._load_since_rows | #780 | row_count marker rewinds to cycle start |
| tests/test_load_since.py::test_neware_head_cell_plus_chunk_equals_full_load | yes | yes | load_since + update_core_data | #780 | #778 oracle with a real chunk |
| tests/test_load_since.py::test_marker_past_end_of_file_gives_empty_chunk_and_same_marker | yes | yes | TxtLoader._load_since_rows | #780 | empty new_raw contract |
| tests/test_load_since.py::test_load_since_does_not_poison_the_parse_cache | yes | yes | TxtLoader._load_since_rows / loader | #780 | `_parsed_frame` cleared |
| tests/test_load_since.py::test_maccor_load_since_matches_full_read_and_row_marker | yes | yes | maccor_txt.load_since | #780 | multi-line header; mid-cycle caller marker caveat |
| tests/test_load_since.py::test_arbin_res_load_since_seeks_on_datapoint_and_rewinds_to_cycle_start | yes | yes | arbin_res.load_since | #780 | skip without mdbtools |
| tests/test_load_since.py::test_arbin_sql_load_since_filters_on_datapoint | yes | yes | arbin_sql.load_since | #780 | mocked `_query_sql` |
| tests/test_load_since.py::test_arbin_sql_query_gets_a_datapoint_clause | yes | yes | arbin_sql._query_sql | #780 | SQL clause on the fully qualified table |
| tests/test_cell_update.py::test_update_on_unchanged_source_is_a_noop | yes | yes | CellpyCell.update / _raw_sources_changed | #164 | size+mtime unchanged → False |
| tests/test_cell_update.py::test_update_after_growth_equals_full_load | yes | yes | CellpyCell.update (incremental) | #164 | head + grown tail == full cellpy.get |
| tests/test_cell_update.py::test_update_twice_tracks_the_marker | yes | yes | updating._marker_from_raw / _load_marker | #164 | two growths; marker rewinds |
| tests/test_cell_update.py::test_update_refreshes_file_id | yes | yes | updating._refresh_fid | #164 | size / last_data_point / lengths; second update no-op |
| tests/test_cell_update.py::test_update_after_cellpy_file_round_trip | yes | yes | raw_loading.ensure_loader | #164 | loader from provenance; mass kept |
| tests/test_cell_update.py::test_update_falls_back_to_full_reload_and_keeps_meta | yes | yes | updating._update_full_reload | #164 | single-cycle head → core rejects → reload |
| tests/test_cell_update.py::test_update_force_reloads_an_unchanged_source | yes | yes | CellpyCell.update(force=True) | #164 | |
| tests/test_cell_update.py::test_update_without_raw_source_raises | yes | yes | CellpyCell.update | #164 | NoDataFound |
| tests/test_cell_update.py::test_update_uses_full_reload_for_non_incremental_loader | yes | yes | CellpyCell.update (protocol gate) | #164 | loader without load_since → full reload |
| tests/test_append_raw.py::test_multi_file_raw_matches_per_file_offsets | yes | yes | CellpyCell.from_raw multi-file | #1226 | single concat == per-file offset arithmetic |
| tests/test_append_raw.py::test_append_raw_matches_full_build | yes | yes | CellpyCell.append_raw | #1226 | == get([f1,f2,f3]); loader reads only new file |
| tests/test_append_raw.py::test_append_raw_into_cellpy_file | yes | yes | CellpyCell.append_raw + save | #1226 | v9 round trip before and after append |
| tests/test_append_raw.py::test_append_raw_skips_recorded_files | yes | yes | updating.raw_file_recorded | #1226 | name + size + mtime |
| tests/test_append_raw.py::test_append_raw_onto_single_file_cell | yes | yes | updating._continuation_raw (harmonized base) | #1226 | steps/summary == full build; raw keeps harmonized extras |
| tests/test_append_raw.py::test_append_raw_rejects_changed_recorded_file | yes | yes | updating.raw_file_recorded | #1226 | ValueError |
| tests/test_append_raw.py::test_append_raw_rejects_legacy_cell | yes | yes | CellpyCell.append_raw | #1226 | native schema only |
| tests/test_streaming_build.py::test_build_continuation_matches_append_raw | yes | yes | streaming.build_cellpy_file (continuation) | #1226 | == get(f1)+append_raw(rest); PEC, Neware split mid-step, Arbin (mdbtools) |
| tests/test_streaming_build.py::test_build_continuation_steps_and_summary_match_multi_file_get | yes | yes | streaming.build_cellpy_file | #1226 | steps (key-sorted) / summary == get([...]) values |
| tests/test_streaming_build.py::test_build_campaign_matches_merge | yes | yes | streaming.build_cellpy_file (campaign) | #1226 | == merge(get(f), mode="campaign") per file |
| tests/test_streaming_build.py::test_append_to_cellpy_file_reads_only_new_files | yes | yes | streaming.append_to_cellpy_file | #1226 | loader spy; no-op leaves file untouched |
| tests/test_streaming_build.py::test_append_to_cellpy_file_campaign_to_new_path | yes | yes | streaming.append_to_cellpy_file (campaign, out=) | #1226 | == campaign build; source unchanged |
| tests/test_streaming_build.py::test_append_to_cellpy_file_rejects_changed_recorded_file | yes | yes | streaming.append_to_cellpy_file | #1226 | ValueError |
| tests/test_streaming_build.py::test_load_raw_false_reads_frames_but_not_raw_rows | yes | yes | v9.load(load_raw=False) + save | #1226 | 0 raw rows; save copies raw member; HDF5 save raises |
| tests/test_streaming_build.py::test_build_keeps_raw_in_memory_bounded | yes | yes | streaming._RawSpool | #1226 | 12 files: held rows < 1.25 x one file; == in-memory |
| tests/test_streaming_build.py::test_build_refuses_existing_target_and_bad_arguments | yes | yes | streaming.build_cellpy_file | #1226 | FileExistsError / bad mode / step_kwargs |
| tests/test_pec_chunked.py::test_chunked_build_matches_whole_file_build | yes | yes | streaming.build_cellpy_file(chunk_rows) | PEC Phase B | continuation + campaign, chunk 4 / 50, 3 PEC files == whole-file build |
| tests/test_pec_chunked.py::test_chunked_build_of_one_export_matches_get | yes | yes | pec_csv.ChunkedRead | PEC Phase B | pec.csv + 54-cycle variant, passthrough None / [] == build and get |
| tests/test_pec_chunked.py::test_chunked_rebase_of_carried_capacity_matches_whole_file | yes | yes | harmonize.ResetState | PEC Phase B | forgotten reset rebased with whole-file threshold |
| tests/test_pec_chunked.py::test_chunked_build_with_interleaved_steps_matches_whole_file | yes | yes | ChunkedRead._next_vendor | PEC Phase B | alternating step numbers; chunks cut at cycle ends |
| tests/test_pec_chunked.py::test_chunked_read_refuses_rows_without_a_cycle_number | yes | yes | ChunkedRead.start | PEC Phase B | LoaderError (",,,," rows) |
| tests/test_pec_chunked.py::test_chunked_read_refuses_cycle_numbers_that_go_back | yes | yes | ChunkedRead.next_frame | PEC Phase B | LoaderError |
| tests/test_pec_chunked.py::test_chunked_append_to_cellpy_file_matches_whole_file_append | yes | yes | streaming.append_to_cellpy_file(chunk_rows) | PEC Phase B | continuation + campaign |
| tests/test_pec_chunked.py::test_chunked_build_holds_about_one_chunk | yes | yes | streaming._fold_chunks | PEC Phase B | parse spy == chunk_rows; held rows <= chunk + 2 cycles + steps |
| tests/test_pec_chunked.py::test_chunked_get_loads_the_first_chunk_only | yes | yes | DataLoader.parse(chunked=) | PEC Phase B | one cycle per chunk; rows == whole read |
| tests/test_pec_chunked.py::test_chunked_get_never_falls_back_to_a_whole_file_read | yes | yes | DataLoader.loader(chunked=) | PEC Phase B | use_harmonized_raw off => LoaderError |
| tests/test_pec_chunked.py::test_chunked_column_whose_type_changes_raises | yes | yes | ChunkedRead.conform | PEC Phase B | LoaderError names passthrough_columns; [] passes |
| tests/test_pec_chunked.py::test_chunked_datetime_format_is_pinned_from_the_first_chunk | yes | yes | DataLoader._to_datetime | PEC Phase B | |
| tests/test_pec_chunked.py::test_chunked_datetime_format_skips_what_pandas_skips | yes | yes | DataLoader._first_date_value | PEC Phase B follow-up | leading "NaT" / "" / "nan" / None; later other format == whole read (NaT) |
| tests/test_pec_chunked.py::test_chunked_build_with_leading_nat_dates_matches_whole_file | yes | yes | DataLoader._to_datetime | PEC Phase B follow-up | "NaT" first rows + ISO rows after 8000; chunk 1000 == whole-file build |
| tests/test_pec_chunked.py::test_chunk_rows_rejects_bad_arguments | yes | yes | streaming._check_chunk_rows | PEC Phase B | 0 / True / non-pec instrument / step_kwargs |
| tests/test_pec_chunked.py::test_get_chunk_rows_matches_whole_file_get | yes | yes | cellreader.get(chunk_rows) | #1251 | one pec.csv, passthrough None / []; routes through build_cellpy_file; frames == get |
| tests/test_pec_chunked.py::test_get_chunk_rows_several_files_skip_the_merge_cap | yes | yes | cellreader.get(chunk_rows) | #1251 | 3 files under max_raw_files_to_merge=1; steps/summary/raw values == get |
| tests/test_pec_chunked.py::test_get_chunk_rows_rejects_what_cannot_chunk | yes | yes | cellreader.get(chunk_rows) | #1251 | neware / 0 / True / usteps / cycle_opening / load_raw=False |
| tests/test_pec_chunked.py::test_get_chunk_rows_rejects_a_cellpy_file | yes | yes | cellreader.get(chunk_rows) | #1251 | ValueError, does not chunk a .cellpy |
| tests/test_pec_chunked.py::test_get_chunk_rows_needs_a_raw_file | yes | yes | cellreader.get(chunk_rows) | #1251 | no filename |
| tests/test_live_poll.py::test_poll_updates_on_growth_and_stops_at_max_polls | yes | yes | utils.live.poll | #781 | fake clock grows file; result == full load |
| tests/test_live_poll.py::test_poll_from_path_fires_on_update_for_the_initial_load | yes | yes | utils.live.poll (path input) | #781 | |
| tests/test_live_poll.py::test_poll_stops_on_until | yes | yes | utils.live._should_stop | #781 | |
| tests/test_live_poll.py::test_poll_stops_when_source_complete | yes | yes | utils.live.poll / CellpyCell.source_complete | #781 | |
| tests/test_live_poll.py::test_poll_stops_on_timeout | yes | yes | utils.live._should_stop | #781 | monotonic patched |
| tests/test_live_poll.py::test_poll_records_update_errors_unless_raise_errors | yes | yes | utils.live.poll | #781 | |
| tests/test_live_poll.py::test_poll_keyboard_interrupt_returns_the_cell | yes | yes | utils.live.poll | #781 | |
| tests/test_live_poll.py::test_processor_module_is_gone | yes | yes | utils.processor (deleted) | #781 | guards against resurrection |
| tests/test_batch_live.py::test_refresh_reports_per_cell_and_updates_summaries | yes | yes | Batch.refresh | #782 | one of two cells grows; summaries cache cleared |
| tests/test_batch_live.py::test_refresh_subset_and_error_capture | yes | yes | Batch.refresh(labels, raise_errors) | #782 | |
| tests/test_batch_live.py::test_update_live_does_not_reload | yes | yes | Batch.update(live=True) | #782 | returns same BatchResult |
| tests/test_batch_live.py::test_poll_refreshes_and_reruns_report | yes | yes | Batch.poll | #782 | fake clock; last_report rebuilt |
| tests/test_batch_live.py::test_poll_stops_on_until_and_complete | yes | yes | Batch.poll stop conditions | #782 | |
| tests/test_batch_live.py::test_poll_stops_on_cell_error | yes | yes | Batch.poll | #782 | |
| tests/test_dbreader.py::test_missing_column_warns_once | yes | yes | readers.dbreader.Reader._pick_info | #1008 | warn-once per missing header |
| tests/test_dbreader.py::test_nom_cap_specifics_column_reaches_pages | yes | yes | batch._dbengine._create_pages_dict | #1008 | db value → pages |
| tests/test_dbreader.py::test_excel_unit_row_does_not_rescale_nominal_capacity | yes | yes | readers.dbreader.Reader.get_nom_cap | #1131 | Ah/g unit row ignored; 3.5 stays 3.5 |
| tests/test_dbreader.py::test_simple_db_engine_skip_file_search_excel_reader | yes | yes | batch._dbengine.simple_db_engine / find_files | #1017 | skip_file_search frames one row per cell |
| tests/test_batch.py::test_find_files_skip_file_search_pads_missing_columns | no | – | batch._dbengine.find_files | #1017 | unit detail; engine test covers the gate |
| tests/test_batch_v3_facade.py::test_load_warns_when_journal_autoload_shadows_db | yes | yes | batch.facade.load | #1008 | cached journal + db args |
| tests/test_batch_v3_facade.py::test_load_autoload_without_db_args_is_quiet | yes | yes | batch.facade.load | #1008 | no false warning |
| tests/test_collect.py::test_every_summary_family_is_collectable_with_its_own_options | yes | yes | plotting.registry.PlotFamily.summary_options + collect_summaries | #868/#1009 | now also rejects undeclared (extra) columns |
| tests/test_collect.py::test_collect_summaries_literal_cv_column_list | yes | yes | collect.summary.collect_summaries | #1009 | `*_cv` in list → literal, no expansion |
| tests/test_collect.py::test_summary_options_requests_declared_cv_columns_literally | yes | yes | plotting.registry.PlotFamily.summary_options | #1009 | fullcell columns tuple |
| tests/test_collected_summary_directions.py::test_split_direction_prefix_suffix_midname_and_none | yes | yes | plotting.collected.split_direction | #1009 | panel/direction split |
| tests/test_collected_summary_directions.py::test_pretty_labels_for_panel_keys | yes | yes | plotting.collected._pretty_variable_label | #1009 | panel-key labels, non-CV, mod_01 |
| tests/test_collected_summary_directions.py::test_charge_and_discharge_share_a_panel_with_dash_styles | yes | yes | plotting.collected.summary_plotter | #1009 | 2 panels, dash, shared series legendgroup |
| tests/test_collected_summary_directions.py::test_direction_buttons_hide_one_direction | yes | yes | plotting.collected.summary_plotter | #1193 | Charge/Discharge restyle indices; CE omitted |
| tests/test_collected_summary_directions.py::test_spread_direction_buttons_include_bands | yes | yes | plotting.collected.spread_plot | #1193 | spread mean + bands on the matching button |
| tests/test_collected_summary_directions.py::test_combine_directions_false_keeps_one_facet_per_variable | yes | yes | plotting.collected.summary_plotter | #1009 | opt-out |
| tests/test_collected_summary_directions.py::test_lone_direction_stays_solid_without_direction_legend | yes | yes | plotting.collected.summary_plotter | #1096 | lone direction: solid, no legend2 |
| tests/test_collected_summary_directions.py::test_unpaired_direction_stays_solid_beside_a_combined_panel | yes | yes | plotting.collected.summary_plotter | #1096 | lone panel beside a combined one |
| tests/test_collected_summary_directions.py::test_lone_discharge_spread_stays_solid | yes | yes | plotting.collected.spread_plot | #1096 | discharge-only spread stays solid |
| tests/test_collected_summary_directions.py::test_no_direction_tokens_means_no_direction_legend | yes | yes | plotting.collected.summary_plotter | #1009 | untouched frame |
| tests/test_collected_summary_directions.py::test_y_ranges_accept_original_variable_names | yes | yes | plotting.collected.summary_plotter | #1009 | key translation |
| tests/test_collected_summary_directions.py::test_order_variables_accept_original_variable_names | yes | yes | plotting.collected.summary_plotter | #1009 | key translation |
| tests/test_filefinder.py::test_search_for_files_recursive | no | no | filefinder.search_for_files default ext | #1028 | constructed name; inventory already essential |
| tests/test_cell_readers.py::test_search_for_files | no | no | filefinder.search_for_files default ext | #1028 | same; leave unmarked |
| tests/test_bad_fixtures.py::test_missing_column_raises_loader_error | yes | yes | custom.DataLoader.validate | #761 | declared-but-absent vendor column |
| tests/test_cli_mcp.py::test_install_help_lists_list_clients | yes | yes | cli.mcp_install --list-clients | #1051 | advertised flag must exist |
| tests/test_cli_mcp.py::test_list_clients_calls_the_package_and_does_not_write | yes | yes | cli_api.mcp_install list_clients | #1051 | must not call install() |
| tests/test_cli_mcp.py::test_list_clients_without_helpers_fails_and_does_not_write | yes | yes | cli_api._mcp_list_clients | #1051 | no invented path table |
| tests/test_cli_mcp.py::test_list_clients_absent_package_uses_the_install_hint | yes | yes | cli_api.mcp_install | #1051 | same pip hint as serve |
| tests/test_cli_mcp.py::test_cli_list_clients_does_not_write | yes | yes | cli mcp install --list-clients | #1051 | CLI path; no restart hint |
| tests/test_cli_plugins.py (whole file) | yes | yes | cellpy.cli_plugins discover / load | #1055 | lazy scan, fail-soft, first-wins; no live CLI mount |
| tests/test_cli_plugin_mount.py (whole file) | yes | yes | cli.py CellpyCLIGroup / LazyPluginGroup | #1058 | --help lists stub; invoke loads; built-in wins |
| tests/test_cli_light_import.py::test_help_and_info_version_do_not_import_a_cli_plugin | yes | yes | cli plugin stub attach | #1058 | canary module must stay out of sys.modules |
| tests/test_cli_connectors_plugin.py::test_help_lists_installed_connectors_without_importing_it | yes | yes | live cellpy-connectors stub | #1060 | skip if dist missing (conda) |
| tests/test_cli_connectors_plugin.py::test_connectors_ping_runs_the_installed_plugin | yes | yes | cellpy connectors ping | #1060 | skip if dist missing (conda) |
| tests/test_cli_connectors_plugin.py::test_import_cellpy_does_not_import_connectors | yes | yes | import cellpy isolation | #1060 | skip if dist missing (conda) |
| tests/test_metadata_sources.py::test_protocol_is_structural | yes | yes | metadata_sources.contract Protocols | #784 | public contract shape |
| tests/test_metadata_sources.py::test_fetch_meta_returns_validated_records_with_timestamp | yes | | metadata_sources.registry.fetch_meta | #784 | |
| tests/test_metadata_sources.py::test_fetch_meta_unknown_source_is_empty_layer_unless_strict | yes | yes | fetch_meta null object | #784 | cellpy law: empty layer, cell still loads |
| tests/test_metadata_sources.py::test_fetch_meta_auth_error_is_never_swallowed | yes | yes | fetch_meta | #784 | security posture |
| tests/test_metadata_sources.py::test_external_beats_raw_file_and_defaults_but_not_journal_or_kwargs | yes | yes | MetaResolver external= precedence | #784 | precedence + origins provenance |
| tests/test_metadata_sources.py::test_cell_fetch_meta_applies_record_and_links | yes | | CellpyCell.fetch_meta / external_links | #784 | uses `cell` fixture |
| tests/test_metadata_sources.py::test_external_links_survive_save_and_load | no | | v9 meta.json external_links | #784 | save/get round-trip |
| tests/test_metadata_sources.py (other 29) | no | | contract validation, registry discovery, conformance kit, resolver ordering | #784 | offline |
| tests/test_push_meta.py::test_push_sends_the_raw_file_and_the_cell_name | yes | yes | cell_metadata.push_meta | #1438 | loads testdata pec.csv |
| tests/test_push_meta.py::test_loading_saving_and_updating_never_push | yes | yes | get / save / update / fetch_meta | #1438 | a push only happens on an explicit call |
| tests/test_push_meta.py::test_a_source_without_push_support_gives_a_clear_error | yes | yes | registry.get_push_source | #1438 | also in a dry run |
| tests/test_metadata_source_files.py::test_file_refs_are_coerced_and_ordered | yes | yes | MetaRecord.files / FileRef | #1107 | contract shape |
| tests/test_metadata_source_files.py::test_validate_record_rejects_bad_file_refs | yes | yes | validate_record file checks | #1107 | adapter conformance |
| tests/test_metadata_source_files.py::test_get_from_source_opens_pointed_files_without_filefinder | yes | yes | cellpy.get(source=) | #1107 | monkeypatched filefinder raises |
| tests/test_metadata_source_files.py::test_explicit_keywords_beat_the_source | yes | yes | get precedence kwargs > source | #1107 | |
| tests/test_metadata_source_files.py::test_record_without_files_falls_back_to_filefinder | yes | yes | get fallback parity | #1107 | today's behaviour kept |
| tests/test_metadata_source_files.py (other 9) | no | | strict default, NoDataFound, enrichment, save/load of ExternalLink.files, .cellpy pointer | #1107 | uses testdata .res |
| tests/test_batch_from_source.py::test_pages_carry_metadata_and_pointers | yes | yes | batch.source.pages_from_records | #1107 | offline DictMetadataSource |
| tests/test_batch_from_source.py::test_rows_without_pointers_use_the_journal_file_search | yes | yes | pages_from_records → _dbengine.find_files | #1107 | only rows lacking pointers |
| tests/test_batch_from_source.py::test_from_source_builds_pages_like_a_journal | yes | | Batch.from_source | #1107 | |
| tests/test_batch_from_source.py::test_update_loads_pointed_files_and_stamps_links | yes | | Batch.update → _stamp_external_links | #1107 | loads testdata |
| tests/test_batch_from_source.py (other 7) | no | | naming, duplicates, file_search=False, session round-trip, strict/no-record errors | #1107 | offline |
| tests/test_source_file_hints.py::test_mtime_epoch | yes | yes | updating._mtime_epoch | #1124 | offline, parametrized |
| tests/test_source_file_hints.py::test_hint_matches_only_when_every_recorded_stat_agrees | yes | yes | updating._source_hint_matches_loaded | #1124 | offline |
| tests/test_source_file_hints.py::test_link_keeps_stat_carrying_raw_refs_and_round_trips | yes | yes | MetaRecord.link / ExternalLink.file_refs dict round trip | #1124 | byte-identical old docs |
| tests/test_source_file_hints.py::test_matching_hint_skips_stat | yes | yes | updating._raw_sources_changed hint path | #1124 | OtherPath.stat spy, loads testdata .res |
| tests/test_source_file_hints.py::test_differing_size_falls_back_to_stat | yes | yes | hint mismatch → stat | #1124 | proves the spy sees stat |
| tests/test_source_file_hints.py::test_record_without_stats_behaves_as_today | yes | yes | no-hint parity | #1124 | today's behaviour kept |
| tests/test_source_file_hints.py (other 6) | no | | mtime-only, bad mtime, force, save/load, re-fetch, batch refresh | #1124 | uses testdata .res |
| tests/test_uri_map.py::test_parse_uri_map_orders_longest_prefix_first | yes | yes | metadata_sources.uri_map.parse_uri_map | #1222 | offline |
| tests/test_uri_map.py::test_local_path | yes | yes | metadata_sources.uri_map.local_path | #1222 | offline, parametrized: segments, UNC, drive letters, ssh pass-through |
| tests/test_uri_map.py::test_traversal_out_of_the_mapped_folder_is_refused | yes | yes | metadata_sources.uri_map._join_inside | #1222 | plain, %2e%2e, double-encoded, backslash `..`; security review |
| tests/test_uri_map.py::test_root_like_mapped_folders_work | yes | yes | metadata_sources.uri_map._join_inside containment | #1222 | roots `/`, `.`, `C:/`, `../data`, ssh; traversal still refused |
| tests/test_uri_map.py::test_unmapped_unsupported_scheme_names_the_setting | yes | yes | metadata_sources.uri_map.local_path | #1222 | error names CELLPY_URI_MAP |
| tests/test_uri_map.py::test_env_wins_over_config | yes | yes | metadata_sources.uri_map.configured_uri_map | #1222 | env vs config.paths.uri_map |
| tests/test_uri_map.py::test_get_from_source_opens_the_mapped_path_and_keeps_the_stored_uri | yes | yes | cellreader._resolve_from_source / uri_is_path | #1222 | loads testdata pec.csv via smb:// URI, then update() |
| tests/test_uri_map.py::test_batch_pages_get_local_names_and_links_keep_stored_uris | yes | yes | batch.source.pages_from_records | #1222 | offline |
| tests/test_uri_map.py (other 4) | no | | bad entries, dot segments, file://, unmapped get error | #1222 | |
| tests/test_docstring_sections.py::test_docstrings_use_plural_examples_section | yes | yes | docstring `Examples:` titles under `src/cellpy` (griffe parses only the plural) | #1128 | stdlib `ast` scan, <1 s; stops the API-docs blockquote regression |
| tests/test_neware_nda_two_stage.py::test_raw_units_follow_fastnda_column_suffixes | yes | yes | neware_nda.get_raw_units | #1149 | suffix contract, no file |
| tests/test_neware_nda_two_stage.py::test_charge_and_discharge_unit_suffixes_must_agree | yes | yes | neware_nda.units_from_fastnda_columns | #1149 | ValueError on disagree |
| tests/test_neware_nda_two_stage.py::test_local_ndax_current_and_capacity_stay_in_milli_units | no | | neware_nda load of a real ndax | #1149 | skips unless gitignored local/data file is present |
| tests/test_neware_nda_two_stage.py::test_aux_map_maps_fastnda_aux_channels | yes | yes | neware_nda.aux_map_from_fastnda_columns | #1184 | BTS85 aux names, no file |
| tests/test_neware_nda_two_stage.py::test_second_cell_probe_is_named_from_its_channel_id | yes | yes | neware_nda.aux_map_from_fastnda_columns | #1184 | only the first probe is aux_temperature_cell |
| tests/test_neware_nda_two_stage.py::test_unknown_aux_names_are_not_mapped | yes | yes | neware_nda.aux_map_from_fastnda_columns | #1184 | humidity / setpoint left out |
| tests/test_neware_nda_two_stage.py::test_declarations_without_aux_columns_are_unchanged | yes | yes | neware_nda.DataLoader.declarations | #1184 | empty aux_map |
| tests/test_neware_nda_two_stage.py::test_declarations_declare_aux_channels_found_by_parse | yes | yes | neware_nda.DataLoader.declarations | #1184 | single-cell voltage never potential; not in dropped |
| tests/test_neware_nda_two_stage.py::test_bts85_ndax_keeps_cell_temperature | no | | neware_nda load of testdata BTS85 ndax | #1184 | end to end; raw_plot(y="aux_temperature_cell") |
| tests/test_raw_cycle_info_prepare.py::test_cycle_info_plot_backend_matplotlib | yes | yes | plotutils.cycle_info_plot matplotlib return | #1158 | None, or an axes tuple with get_axes |
| tests/test_raw_cycle_info_prepare.py::test_cycle_info_plot_plotly_returns_none_unless_get_axes | yes | yes | plotutils.cycle_info_plot plotly return | #1158 | None, or a figure with show |
| tests/test_cycle_opening.py::test_default_is_off_and_keeps_the_tester_counter | yes | yes | CellpyCell.cycle_opening default | #359 | None == today's frames |
| tests/test_cycle_opening.py::test_charge_opening_regroups_a_discharge_first_test | yes | yes | step_tables._renumber_cycles | #359 | neware_uio [D..C]x4 -> [D] [C D].. [C] |
| tests/test_cycle_opening.py::test_capacities_follow_the_new_cycles | yes | yes | make_step_table + make_summary | #359 | totals conserved; charge pairs with next discharge |
| tests/test_cycle_opening.py::test_raw_cumulative_capacity_restarts_each_new_cycle | yes | yes | step_tables._renumber_cycles raw write-back | #359 | cumulative_* reset at new boundaries |
| tests/test_cycle_opening.py::test_already_charge_first_test_is_unchanged | yes | yes | step_tables._renumber_cycles no-op | #359 | pec.csv identical frames |
| tests/test_cycle_opening.py::test_make_step_table_again_is_a_noop | yes | yes | make_step_table idempotence | #359 | |
| tests/test_cycle_opening.py::test_cellpy_file_round_trip | yes | yes | meta_archive cycle_opening key | #359 | v9 meta.json |
| tests/test_cycle_opening.py::test_files_without_the_setting_load_as_off | yes | yes | meta_archive | #359 | key absent -> None |
| tests/test_cycle_opening.py::test_get_cellpy_file_with_new_opening_renumbers | yes | yes | cellpy.get (cellpy-file path) | #359 | rebuild when value changes |
| tests/test_cycle_opening.py::test_get_cellpy_file_without_raw_refuses_renumbering | yes | yes | cellpy.get load_raw=False | #359 | ValueError |
| tests/test_cycle_opening.py::test_update_keeps_the_renumbering | yes | yes | CellpyCell.update (full reload) | #359 | head + grown file == full renumbered get |
| tests/test_cycle_opening.py::test_append_raw_renumbers_the_new_rows | yes | yes | CellpyCell.append_raw | #359 | == get([p0,p1,p2], cycle_opening) |
| tests/test_cycle_opening.py::test_batch_load_forwards_cycle_opening | yes | yes | batch.load kwarg routing | #359 | |
| tests/test_cycle_opening.py::test_invalid_value_raises | yes | yes | cycle_opening setter | #359 | StepDirection validation |
| tests/test_cycle_opening.py::test_legacy_schema_cell_refuses | yes | yes | step_tables._renumber_cycles | #359 | native schema only |
| tests/test_cycle_opening.py::test_streaming_continuation_refuses | yes | yes | streaming.build_cellpy_file | #359 | ValueError |
| tests/test_cycle_opening.py::test_streaming_append_to_renumbered_file_refuses | yes | yes | streaming.append_to_cellpy_file | #359 | ValueError |
| tests/test_cycle_opening.py::test_streaming_append_of_recorded_files_is_a_noop | yes | yes | streaming.append_to_cellpy_file | #359 | recorded files: [] before the cycle_opening check |
| tests/test_cycle_opening.py::test_usteps_refuses_and_keeps_the_step_table | yes | yes | make_step_table | #359 | usteps=True raises early; steps untouched |
| tests/test_otherpath_ssh_config.py::test_host_alias_rewrites_endpoint_and_uses_identity_file | yes | yes | otherpath SSH HostName / IdentityFile | #687 | alias stays in the URI; connect uses HostName |
| tests/test_otherpath_ssh_config.py::test_relative_include_is_read_from_ssh_dir | yes | yes | otherpath Include | #687 | relative Include is under ~/.ssh |
| tests/test_otherpath_ssh_config.py::test_uri_user_and_port_win_over_ssh_config | yes | yes | otherpath authority precedence | #687 | URI user and port win |
| tests/test_otherpath_ssh_config.py::test_env_key_wins_over_identity_file | yes | yes | otherpath._credentials_from_env | #687 | CELLPY_KEY_FILENAME wins |
| tests/test_otherpath_ssh_config.py::test_env_password_wins_over_identity_file | yes | yes | otherpath._credentials_from_env | #687 | password used only when no key |
| tests/test_otherpath_ssh_config.py::test_plain_hostname_is_not_rewritten | yes | yes | otherpath._resolved_authority | #687 | a real hostname is unchanged |
| tests/test_otherpath_ssh_config.py::test_other_host_does_not_pick_up_the_alias_key | yes | yes | otherpath._ssh_config_for_host | #687 | another Host block does not leak |
| tests/test_otherpath_ssh_config.py::test_missing_identity_file_names_the_ssh_config | yes | yes | otherpath._credentials_from_env | #687 | missing IdentityFile is FileNotFoundError |
| tests/test_otherpath_ssh_config.py::test_check_connection_reports_the_short_name_rewrite | yes | yes | connections.check_connection | #687 | diagnostic prints the rewrite |
| tests/test_cell_name_get.py (module) | yes | yes | cellreader.get cell_name / streaming.build_cellpy_file | #1255 | stored name wins over the filename; keyword is not forwarded |

**Columns**

- **Essential?** — currently marked with the configured pytest marker.
- **Always?** — should stay essential even after the originating issue closes.
- **Code under test** — modules/symbols (graphify can help).
- **Issue** — GitHub number that introduced or last reviewed the test.
- **Notes / demote?** — why essential, or candidate for demotion.

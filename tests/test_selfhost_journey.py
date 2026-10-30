from scripts.demos.demo_selfhost_research import run_demo


def test_discovery_thesis_catalog_and_restore(tmp_path):
    result=run_demo(tmp_path)
    assert result['automatic_feed_imports'] and result['backup_verified_and_restored']
    assert result['thesis_status']=='breached' and result['repeat_import_idempotent']

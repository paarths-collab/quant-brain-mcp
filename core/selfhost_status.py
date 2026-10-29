"""Privacy-safe capabilities and operational readiness for an authenticated owner."""
import importlib.util
import os
import shutil


class SelfhostStatus:
    def __init__(self,path):
        self.path=path

    def get_system_status(self,owner):
        from scripts.monitor_filings import get_worker_health
        from core.company_universe import CompanyUniverse
        from core.fact_store import FactStore
        with FactStore(self.path)._connection() as db:
            healthy=db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        return {'model_provider_required':False,'transports':['stdio','streamable-http'],
                'http_authentication':'operator-provisioned bearer tokens','oauth_login_implemented':False,
                'research_database':{'readable':healthy},'filing_worker':get_worker_health(self.path,owner),
                'sec_identification_configured':bool(os.environ.get('QUANT_SEC_USER_AGENT','')),
                'pdf_dependencies':{'pikepdf':importlib.util.find_spec('pikepdf') is not None,
                                    'tesseract':shutil.which('tesseract') is not None},
                'company_coverage':CompanyUniverse(self.path).search(owner,limit=1)['coverage_count'],
                'optional_agent_research':'Separate opt-in runtime; direct MCP tools do not call a model',
                'warnings':['Configured SEC identification does not prove source access.',
                            'Worker health describes poll execution; inspect issuer source status for actual filing updates.',
                            'OCR output requires review. Database quick_check is not a backup restore test.']}

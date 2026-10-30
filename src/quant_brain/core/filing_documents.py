"""Owner-scoped preprocessing receipts; OCR is review material, never automatic facts."""
import base64
import hashlib
import json
import re

from quant_brain.core.document_processing import preprocess_pdf
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.financial_facts import InsufficientEvidence
from quant_brain.core.thesis_service import _text


class FilingDocuments:
    def __init__(self, path=None):
        self.store = FactStore(path)
        self.archive = RetrievalService(path)

    @staticmethod
    def _schema(db):
        db.execute('CREATE TABLE IF NOT EXISTS processed_filings (owner TEXT NOT NULL,id TEXT NOT NULL,entity_id TEXT NOT NULL,payload TEXT NOT NULL,checksum TEXT NOT NULL,PRIMARY KEY(owner,id))')

    def preprocess_filing(self, owner, entity_id, content_base64=None, repair=False, ocr=False, pages=None,
                          source_url=None, archive_id=None):
        import os
        if os.environ.get('QUANT_PDF_ENABLED','1') != '1':
            return {'status':'needs_action','code':'pdf_processing_disabled','reason':'Native PDF processing is disabled by the operator'}
        owner, entity_id = _text(owner,'owner'), _text(entity_id,'entity_id')
        if not re.fullmatch(r'(?:US:[0-9]{10}|IN:[A-Z0-9_.&-]{1,80})',entity_id):
            raise ValueError('use a canonical US CIK or Indian issuer identifier')
        if sum(v is not None for v in (content_base64,source_url,archive_id))!=1:
            raise ValueError('supply exactly one of content_base64, source_url or archive_id')
        original_receipt=None
        if source_url is not None:
            body,original_receipt=self.archive.retrieve(owner,entity_id,[source_url])
        elif archive_id is not None:
            body,original_receipt=self.archive.read(owner,entity_id,archive_id)
        else:
            if not isinstance(content_base64,str) or len(content_base64) > 56 * 1024 * 1024:
                raise ValueError('filing content exceeds its limit')
            try: body = base64.b64decode(content_base64,validate=True)
            except (ValueError,TypeError): raise ValueError('invalid content_base64') from None
        result = preprocess_pdf(body,repair=repair,ocr=ocr,pages=pages)
        if result['status'] == 'needs_action': return result
        original = original_receipt['archive_id'] if original_receipt else self.archive.archive(owner,entity_id,body,origin='uploaded_filing')
        derived = result.pop('derived_pdf',None)
        derived_id = self.archive.archive(owner,entity_id,derived,origin='uploaded_filing') if derived else None
        payload = {**result,'entity_id':entity_id,'original_archive_id':original,'derived_archive_id':derived_id}
        if original_receipt: payload['source_receipt']=original_receipt
        encoded = json.dumps(payload,sort_keys=True,separators=(',',':'))
        if len(encoded.encode()) > 2 * 1024 * 1024: raise ValueError('processing receipt exceeds its limit')
        key = hashlib.sha256(encoded.encode()).hexdigest()
        with self.store._connection() as db:
            self._schema(db)
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM processed_filings WHERE owner=? AND id=?',(owner,key)).fetchone():
                if db.execute('SELECT COUNT(*) FROM processed_filings WHERE owner=?',(owner,)).fetchone()[0] >= 100:
                    raise ValueError('processing receipt limit reached (100 per owner)')
                db.execute('INSERT INTO processed_filings VALUES (?,?,?,?,?)',(owner,key,entity_id,encoded,key))
        return self.get_preprocessed_filing(owner,key)

    def _load(self, owner, processing_id):
        owner, processing_id = _text(owner,'owner'), _text(processing_id,'processing_id')
        with self.store._connection() as db:
            self._schema(db)
            row = db.execute('SELECT * FROM processed_filings WHERE owner=? AND id=?',(owner,processing_id)).fetchone()
        if not row: raise InsufficientEvidence('Processed filing not found')
        try:
            if hashlib.sha256(row['payload'].encode()).hexdigest() != row['checksum'] or row['checksum'] != processing_id:
                raise ValueError
            result=json.loads(row['payload'])
            if result['entity_id'] != row['entity_id']: raise ValueError
        except (ValueError,KeyError,TypeError): raise FactStoreError('Processing receipt is unreadable') from None
        return result

    def get_preprocessed_filing(self, owner, processing_id, page=None, offset=0, limit=5000):
        if type(offset) is not int or not 0 <= offset <= 1_000_000 or type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError('offset must be 0-1000000; limit must be 1-10000')
        if page is not None and (type(page) is not int or page < 1): raise ValueError('page must be positive')
        result = self._load(owner,processing_id)
        candidates = result.pop('ocr_candidates',[])
        result['processing_id'] = processing_id
        result['ocr_page_count'] = len(candidates)
        if page is None:
            result['ocr_candidates'] = [{**c,'text':c['text'][:500],'truncated':len(c['text'])>500} for c in candidates]
        else:
            selected=next((c for c in candidates if c['page']==page),None)
            if selected is None: raise InsufficientEvidence('OCR page not found')
            text=selected['text']
            result['ocr_candidates']=[{**selected,'text':text[offset:offset+limit],'offset':offset,'total_characters':len(text),
                                       'next_offset':offset+limit if offset+limit<len(text) else None}]
        return result

    def ingest_preprocessed_filing(self, owner, processing_id, document, as_of, reviewed=False):
        if reviewed is not True: raise ValueError('reviewed=true requires the user to inspect the rewritten document against its original')
        result=self._load(owner,processing_id)
        if not result.get('derived_archive_id'):
            raise InsufficientEvidence('OCR text is review-only; record explicitly reviewed source facts instead of automatically ingesting OCR')
        if not isinstance(document,dict) or document.get('entity_id')!=result['entity_id']:
            raise ValueError('document must match the processed issuer')
        if any(key in document for key in ('content_base64','url')):
            raise ValueError('supply document metadata only; bytes come from the retained derived document')
        original, original_receipt=self.archive.read(owner,result['entity_id'],result['original_archive_id'])
        if original_receipt['sha256']!=result['original_sha256']:
            raise FactStoreError('Original filing hash mismatch')
        body, receipt=self.archive.read(owner,result['entity_id'],result['derived_archive_id'])
        if receipt['sha256']!=result['derived_sha256']: raise FactStoreError('Derived filing hash mismatch')
        from quant_brain.core.filing_monitor import FilingMonitor
        monitor=FilingMonitor(self.store.path)
        link={k:result[k] for k in ('original_sha256','derived_sha256','original_archive_id','derived_archive_id')}
        link['processing_id']=processing_id
        link['review_asserted_by_caller']=True
        imported=monitor._import(owner,{**document,'content_base64':base64.b64encode(body).decode()},as_of,_processing=link)
        return {'imports':[imported],'thesis_updates':monitor._update_theses(owner,result['entity_id'],as_of),
                'warnings':['Review was asserted by the caller, not independently attested. Extraction remains unverified; retained original and derived hashes are linked.']}

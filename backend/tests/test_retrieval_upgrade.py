import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from uuid import uuid4
os.environ['LITELLM_LOCAL_MODEL_COST_MAP']='True'
from qdrant_client import AsyncQdrantClient, models
from app.core.config import Settings
from app.services.retrieval_policy import resolve_question, semantic_equivalence, sparse_text, fuse_and_rerank, citation_metadata
from app.services.extraction import Section, chunk_sections
from app.services.model_router import route_model, finalize_route
from app.services.answer_cache import build_scope
from app.services.document_vectors import search_active_chunks
from app.core.errors import AppError

def settings(**kw):
    kw.setdefault('chunk_token_limit',256)
    return Settings(_env_file=None,database_url='postgresql+asyncpg://a:a@localhost/a',redis_url='redis://localhost',celery_broker_url='redis://localhost',celery_result_backend='redis://localhost',**kw)
def point(text,score=.8):
    return models.ScoredPoint(id=str(uuid4()),version=1,score=score,payload={'text':text,'document_id':str(uuid4())})

class PolicyTests(unittest.TestCase):
    def test_cache_material_changes(self):
        for a,b in [('fee 10 USD','fee 20 USD'),('acme deadline','beta deadline'),('refund allowed','refund not allowed'),('2025 policy','2026 policy'),('10 kg','10 lb'),('why allowed','when allowed'),('A before B','B before A'),('ABC-12','ABC-13'),('fee -10','fee 10'),('fee <10','fee >10'),('10 $','10 £'),('US policy','us policy')]:
            with self.subTest(a=a):self.assertFalse(semantic_equivalence(a,b)[0])
    def test_cache_narrow_equivalence(self):
        self.assertTrue(semantic_equivalence('Please explain Acme fees?','explain Acme fees')[0])
    def test_followup_questions_only(self):
        q,m=resolve_question('its limits?',[NS(question='Explain Acme',answer='SECRET')],settings())
        self.assertIn('Acme',q);self.assertNotIn('SECRET',q);self.assertEqual(m['additional_provider_calls'],0)
    def test_independent_and_disabled(self):
        self.assertEqual(resolve_question('What is Acme?',[],settings())[0],'What is Acme?')
        self.assertEqual(resolve_question('its limits',[NS(question='Acme')],settings(retrieval_resolve_followups=False))[0],'its limits')
    def test_history_bound(self):
        self.assertEqual(resolve_question('its limits',[NS(question='x'*2000)],settings())[0],'its limits')
    def test_citations(self):
        m=citation_metadata('Claim [S1] [S99]',[NS(label='S1')]);self.assertFalse(m['citation_labels_valid']);self.assertFalse(m['factual_support_checked'])
    def test_chunk_coverage(self):
        text='First sentence. Second sentence with details.\n\n'*30+'END'
        with patch('app.services.extraction.get_settings',return_value=settings()):chunks=chunk_sections([Section(text,page=3)],800,120)
        self.assertTrue(all(len(c['text'].encode())<=256 and c['page']==3 for c in chunks))
        self.assertEqual(set(range(len(text))),set(i for c in chunks for i in range(c['char_start'],c['char_end'])))
    def test_unicode_limit(self):
        with patch('app.services.extraction.get_settings',return_value=settings()):chunks=chunk_sections([Section('你好世界。'*200)],800,120)
        self.assertTrue(all(len(c['text'].encode())<=256 for c in chunks))
    def test_table_headers(self):
        with patch('app.services.extraction.get_settings',return_value=settings()):chunks=chunk_sections([Section('value '*100,table_header='Product | Price')],800,120)
        self.assertGreater(len(chunks),1);self.assertTrue(all(c['text'].startswith('Product | Price\n') for c in chunks))
    def test_identifier_ranking(self):
        a,b=point('general overview'),point('ABC-12 launch date May 4')
        result=fuse_and_rerank([a,b],[b],'ABC-12 launch date',settings())
        self.assertEqual(result[0].id,b.id);self.assertEqual(result[0].score,b.score)
    def test_routing_and_budget(self):
        result=route_model('What is the fee?',[],[point('fee') for _ in range(3)],settings(),1,Decimal('10'),assembled_input_tokens=555)
        self.assertEqual(result.tier,'small');self.assertEqual(result.estimated_input_tokens,555)
        self.assertEqual(finalize_route(result,600,settings())[0].estimated_input_tokens,600)
        with self.assertRaises(AppError):route_model('fee',[],[point('fee')],settings(),0,Decimal('0'))
    def test_cache_scope_changes(self):
        access=NS(id=uuid4(),membership=NS(user_id=uuid4(),created_at=datetime.now(timezone.utc),role='owner'))
        def scope(cfg,rev=1,gen=1,docs=None):return build_scope(access,rev,gen,docs,[],'fee',cfg,1).eligibility
        a=scope(settings())
        for b in [scope(settings(retrieval_rerank_enabled=False)),scope(settings(),rev=2),scope(settings(),gen=2),scope(settings(),docs=[str(uuid4())])]:self.assertNotEqual(a,b)
        access.membership.user_id=uuid4();self.assertNotEqual(a,scope(settings()))

class VectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_unnamed_dense_and_named_sparse(self):
        c=AsyncQdrantClient(':memory:')
        try:
            await c.create_collection('test',vectors_config=models.VectorParams(size=2,distance=models.Distance.COSINE))
            await c.create_collection('keyword',vectors_config={},sparse_vectors_config={'lexical':models.SparseVectorParams()})
            await c.upsert('test',[models.PointStruct(id=str(uuid4()),vector=[1.,0.])])
            await c.upsert('keyword',[models.PointStruct(id=str(uuid4()),vector={'lexical':sparse_text('ABC-12 fee')})])
            self.assertEqual(len((await c.query_points('keyword',query=sparse_text('ABC-12'),using='lexical')).points),1)
            self.assertEqual(len((await c.query_points('test',query=[1.,0.])).points),1)
        finally:await c.close()
    def fixture(self):
        w,d,v=uuid4(),uuid4(),uuid4()
        row=NS(id=v,document_id=d,number=2,filename='canonical',embedding_model=settings().embedding_model,collection_name='documents')
        db=NS(scalar=AsyncMock(return_value=4),scalars=AsyncMock(return_value=NS(all=lambda:[row])),get=AsyncMock(return_value=object()))
        p=point('ABC-12 fee');p.payload.update(workspace_id=str(w),document_id=str(d),version_id=str(v))
        client=NS(query_points=AsyncMock(return_value=NS(points=[p])))
        return w,v,db,p,client,NS(id=w,membership=NS(user_id=uuid4()))
    async def test_scope_filters_on_both_paths(self):
        w,v,db,p,c,a=self.fixture()
        with patch('app.services.document_vectors.get_settings',return_value=settings()):result,rev=await search_active_chunks(db,c,a,[1.,0.],query_text='ABC-12',settings=settings())
        self.assertEqual(rev,4);self.assertEqual(result[0].payload['filename'],'canonical');self.assertEqual(c.query_points.await_count,2)
        for call in c.query_points.call_args_list:
            f=call.kwargs['query_filter'].model_dump_json();self.assertIn(str(w),f);self.assertIn(str(v),f)
    async def test_optional_failure_fallback(self):
        w,v,db,p,c,a=self.fixture();c.query_points=AsyncMock(side_effect=[NS(points=[p]),TimeoutError()]);m={}
        with patch('app.services.document_vectors.get_settings',return_value=settings()):result,_=await search_active_chunks(db,c,a,[1.],query_text='fee',settings=settings(),metadata=m)
        self.assertEqual(len(result),1);self.assertEqual(m['hybrid_status'],'dense_fallback')
    async def test_wrong_workspace_metadata_rejected(self):
        w,v,db,p,c,a=self.fixture();p.payload['workspace_id']=str(uuid4())
        with patch('app.services.document_vectors.get_settings',return_value=settings()),self.assertRaises(AppError):await search_active_chunks(db,c,a,[1.],query_text='fee',settings=settings())
    async def test_empty_selection_no_search(self):
        db=NS(scalar=AsyncMock(return_value=1),scalars=AsyncMock(return_value=NS(all=lambda:[])),get=AsyncMock(return_value=object()));c=NS(query_points=AsyncMock());a=NS(id=uuid4(),membership=NS(user_id=uuid4()))
        result,_=await search_active_chunks(db,c,a,[1.],document_ids=[],settings=settings());self.assertEqual(result,[]);c.query_points.assert_not_called()


class EvaluationTests(unittest.TestCase):
    def test_metrics_no_fabricated_missing_values(self):
        from evaluation.run import evaluate
        result=evaluate([{'id':'a','relevant_ids':['yes']}],{'a':{'retrieved_ids':['no','yes']}})
        self.assertEqual(result['metrics']['recall_at_k']['value'],1)
        self.assertEqual(result['metrics']['mrr']['value'],.5)
        self.assertIsNone(result['metrics']['cost_usd']['value'])
        self.assertIsNone(result['metrics']['citation_support']['value'])

class AnswerPathTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_evidence_zero_generation_and_reconciles_embedding(self):
        from contextlib import ExitStack
        from time import perf_counter
        from app.api import conversations as api
        from app.api.chat_schemas import QuestionInput
        cfg=settings(embedding_cost_per_million=1)
        conversation=NS(id=uuid4(),turn_count=0,updated_at=None)
        access=NS(id=uuid4(),membership=NS(user_id=uuid4()))
        user=NS(id=access.membership.user_id)
        db=NS(scalar=AsyncMock(return_value=None),execute=AsyncMock(return_value=NS(one=lambda:(1,1))),
              scalars=AsyncMock(return_value=NS(all=lambda:[])),commit=AsyncMock(),add=lambda x:None)
        tracker=NS(create=AsyncMock(),reserve=AsyncMock(),reconcile=AsyncMock(),finish=AsyncMock(),
                   cache_started=perf_counter(),elapsed_ms=lambda:1)
        cache=NS(exact=AsyncMock(return_value=None),semantic=AsyncMock(return_value=None))
        single=NS(acquire_or_wait=AsyncMock(return_value=NS(lease=None,status='disabled',waited_ms=0)))
        llm=NS(complete=AsyncMock())
        request=NS(state=NS(),app=NS(state=NS(session_factory=None,redis=None,qdrant=None,
                   embeddings=NS(encode=AsyncMock(return_value=[[1.]])),llm=llm)))
        async def inline(function,*args,**kwargs):
            return function(*args,**kwargs)
        replacements={'run_in_threadpool':inline,'get_settings':lambda:cfg,'conversation_for':AsyncMock(return_value=conversation),
            'get_or_create_workspace_settings':AsyncMock(return_value=None),'apply_workspace_settings':lambda s,r:s,
            'UsageTracker':lambda *a:tracker,'AnswerCache':lambda *a:cache,'active_versions':AsyncMock(return_value={}),
            'build_scope':lambda *a:NS(eligibility='test'),'SingleFlight':lambda *a:single,
            'search_active_chunks':AsyncMock(return_value=([],1)),'priced_settings':AsyncMock(return_value=cfg),
            'ensure_current_access':AsyncMock(),'lock_workspace_budget':AsyncMock(return_value=(NS(monthly_budget_usd=10),Decimal('10')))}
        with ExitStack() as stack:
            stack.enter_context(patch('app.services.chat_context.token_counter',return_value=10))
            for name,value in replacements.items():stack.enter_context(patch.object(api,name,value))
            turn=await api.answer_question(conversation.id,QuestionInput(request_id=uuid4(),question='Unknown?'),access,user,db,request)
        llm.complete.assert_not_called()
        self.assertEqual(turn.model,'none');self.assertEqual(turn.usage_metadata['request']['llm_calls'],0)
        self.assertEqual(turn.usage_metadata['generation']['completion_tokens'],0)
        tracker.reconcile.assert_awaited_once()
        self.assertGreater(tracker.reconcile.call_args.args[0],0)
        self.assertTrue(turn.context_metadata['insufficient_evidence'])

    async def test_idempotent_replay_never_creates_usage(self):
        from app.api import conversations as api
        from app.api.chat_schemas import QuestionInput
        user=NS(id=uuid4());access=NS(id=uuid4());cid=uuid4()
        data=QuestionInput(request_id=uuid4(),question='fee')
        existing=NS(question='fee',document_ids=None,routing_metadata={})
        db=NS(scalar=AsyncMock(return_value=existing))
        with patch.object(api,'get_settings',return_value=settings()),patch.object(api,'conversation_for',AsyncMock(return_value=NS(id=cid))),patch.object(api,'get_or_create_workspace_settings',AsyncMock()),patch.object(api,'apply_workspace_settings',side_effect=lambda s,r:s),patch.object(api,'UsageTracker') as tracker:
            result=await api.answer_question(cid,data,access,user,db,NS())
        self.assertIs(result,existing);tracker.assert_not_called()


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    fixture = VectorTests.fixture
    async def test_membership_revoked_before_results(self):
        _,_,db,_,client,access=self.fixture()
        db.get=AsyncMock(return_value=None)
        with patch('app.services.document_vectors.get_settings',return_value=settings()),self.assertRaises(AppError):
            await search_active_chunks(db,client,access,[1.],settings=settings())

    async def test_revision_changes_discard_results(self):
        _,_,db,_,client,access=self.fixture()
        db.scalar=AsyncMock(side_effect=[1,2,2,3,3,4])
        with patch('app.services.document_vectors.get_settings',return_value=settings()),self.assertRaises(AppError) as error:
            await search_active_chunks(db,client,access,[1.],settings=settings())
        self.assertEqual(error.exception.code,'corpus_changing')

    async def test_cleanup_covers_dense_and_keyword_indexes(self):
        from app.services.document_vectors import remove_vectors
        client=NS(collection_exists=AsyncMock(return_value=True),delete=AsyncMock())
        workspace,doc,version=uuid4(),uuid4(),uuid4()
        await remove_vectors(client,'documents',workspace,doc,version)
        self.assertEqual([c.kwargs['collection_name'] for c in client.delete.call_args_list],['documents','documents_lexical_v2'])
        for call in client.delete.call_args_list:
            payload=call.kwargs['points_selector'].model_dump_json()
            self.assertIn(str(workspace),payload);self.assertIn(str(doc),payload);self.assertIn(str(version),payload)

if __name__=='__main__':unittest.main()

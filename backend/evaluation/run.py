"""Offline metrics for JSONL application predictions; never calls a provider."""
import argparse
import json
import math
import re
from pathlib import Path
from statistics import mean


def evaluate(cases, predictions, k=8, judgments=None):
    metrics={key:[] for key in ('recall_at_k','mrr','ndcg_at_k','answer_exact_match','citation_label_validity',
                                'citation_support','semantic_cache_false_hit','latency_ms','cost_usd','scope_violation','generation_call_mismatch')}
    judgments=judgments or {}
    for case in cases:
        if case['id'] not in predictions:
            continue
        p=predictions[case['id']]
        ranked=list(dict.fromkeys(p.get('retrieved_ids',[])))[:k]
        relevant=set(case.get('relevant_ids',[]))
        if relevant:
            metrics['recall_at_k'].append(len(set(ranked)&relevant)/len(relevant))
            metrics['mrr'].append(next((1/(i+1) for i,x in enumerate(ranked) if x in relevant),0))
            dcg=sum(1/math.log2(i+2) for i,x in enumerate(ranked) if x in relevant)
            ideal=sum(1/math.log2(i+2) for i in range(min(k,len(relevant))))
            metrics['ndcg_at_k'].append(dcg/ideal)
        if 'answer' in p and case.get('reference_answer') is not None:
            normalize=lambda x:re.sub(r'\s+',' ',re.sub(r'\[S\d+\]','',x)).strip().casefold()
            metrics['answer_exact_match'].append(float(normalize(p['answer'])==normalize(case['reference_answer'])))
        if 'answer' in p and 'source_labels' in p:
            cited=set(re.findall(r'\[(S\d+)\]',p['answer']))
            metrics['citation_label_validity'].append(float(cited<=set(p['source_labels'])))
        if p.get('cache_status')=='semantic_hit' and 'cache_equivalent' in case:
            metrics['semantic_cache_false_hit'].append(float(not case['cache_equivalent']))
        if 'expected_generation_calls' in case and 'generation_calls' in p:
            metrics['generation_call_mismatch'].append(float(p['generation_calls'] != case['expected_generation_calls']))
        if 'forbidden_ids' in case:
            metrics['scope_violation'].append(float(bool(set(ranked)&set(case['forbidden_ids']))))
        for key in ('latency_ms','cost_usd'):
            if p.get(key) is not None:metrics[key].append(p[key])
        judgment=judgments.get(case['id'],{})
        if judgment.get('citation_support') is not None:
            metrics['citation_support'].append(float(judgment['citation_support']))
    return {'dataset':'synthetic starter; not representative production evidence','evaluated_cases':len(set(predictions)&{c['id'] for c in cases}),
            'metrics':{key:{'value':mean(values) if values else None,'observations':len(values)} for key,values in metrics.items()},
            'notes':'Missing measurements remain null. Exact match is a strict reference comparison, not a semantic quality score. Citation support requires independent judgments.'}


def load_lines(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases',default=str(Path(__file__).with_name('starter.jsonl')))
    parser.add_argument('--predictions',required=True,help='JSONL: id, retrieved_ids, optional answer/source_labels/cache_status/latency_ms/cost_usd')
    parser.add_argument('--judgments',help='Optional independent human/model judgments JSONL: id, citation_support (0..1); graded separately outside runtime')
    parser.add_argument('--k',type=int,default=8)
    args=parser.parse_args()
    if args.k<1:parser.error('--k must be positive')
    print(json.dumps(evaluate(load_lines(args.cases),{x['id']:x for x in load_lines(args.predictions)},args.k,
                             {x['id']:x for x in load_lines(args.judgments)} if args.judgments else None),indent=2))

if __name__=='__main__':main()

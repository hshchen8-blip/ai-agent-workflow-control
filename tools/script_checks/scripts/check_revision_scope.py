"""Read-only beat comparison for a user-scoped script revision; no approval inference."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path


def episode(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError('input must be an object')
    payload = data.get('script_payload', data)
    value = payload.get('episode') if isinstance(payload, dict) else None
    if not isinstance(value, dict) or not isinstance(value.get('beats'), list):
        raise ValueError('input must contain episode.beats')
    return value


def beat_map(ep: dict) -> dict:
    result = {}
    for item in ep['beats']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'].strip():
            raise ValueError('each beat needs a nonempty string id')
        if item['id'] in result:
            raise ValueError('duplicate beat id: ' + item['id'])
        result[item['id']] = item
    return result


def compare(before: dict, after: dict, allowed: set[str]) -> dict:
    old, new = beat_map(episode(before)), beat_map(episode(after))
    known = set(old) | set(new)
    common = set(old) & set(new)
    changed = sorted(i for i in common if old[i] != new[i])
    added, removed = sorted(set(new)-set(old)), sorted(set(old)-set(new))
    unexpected = sorted((set(changed) | set(added) | set(removed))-allowed)
    reordered = [i for i in old if i in common] != [i for i in new if i in common]
    unknown = sorted(allowed-known)
    return {'scope_status':'PASS' if not unexpected and not reordered and not unknown else 'FAIL',
            'allowed_beat_ids':sorted(allowed),'changed_beat_ids':changed,'added_beat_ids':added,
            'removed_beat_ids':removed,'unexpected_beat_ids':unexpected,'existing_order_changed':reordered,
            'unknown_allowed_beat_ids':unknown,'protected_beat_count':len(known-allowed),
            'scope':'beat objects and existing order only; metadata/facts/packaging/approval require separate checks',
            'human_approval_inferred':False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before', required=True, type=Path)
    parser.add_argument('--after', required=True, type=Path)
    parser.add_argument('--allowed-beat', action='append', default=[])
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        old_raw, new_raw = args.before.read_bytes(), args.after.read_bytes()
        report = compare(json.loads(old_raw.decode('utf-8')), json.loads(new_raw.decode('utf-8')), set(args.allowed_beat))
        report['inputs'] = {'before_sha256':hashlib.sha256(old_raw).hexdigest(),'after_sha256':hashlib.sha256(new_raw).hexdigest()}
        if args.out:
            if args.out.resolve() in {args.before.resolve(),args.after.resolve()}:
                raise ValueError('report cannot overwrite either input')
            if args.out.exists():
                raise ValueError('report already exists; use a new revision path')
            args.out.parent.mkdir(parents=True,exist_ok=True)
            with args.out.open('x',encoding='utf-8') as handle:
                handle.write(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    except (OSError,ValueError) as exc:
        print('INPUT_ERROR:',exc)
        return 2
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['scope_status']=='PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Read bounded, completed turn usage from an explicitly supplied JSONL file."""
import json
import math
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from workers import Delegations, aggregate


def _number(value):
    return (isinstance(value, int) and not isinstance(value, bool) and value >= 0) or (isinstance(value, float) and math.isfinite(value) and value >= 0)


def collect(path: Path, source: str, turns: int = 1, *, require_open: bool = False) -> dict:
    if source not in ('codex', 'claude-code') or not isinstance(turns, int) or turns < 1:
        return {}
    completed = deque(maxlen=turns)
    agents = Delegations()
    current = None
    cumulative = None
    seen_count = False
    try:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except (ValueError, TypeError):
                    # A torn line could hide a boundary; don't join across it.
                    current = None
                    cumulative = None
                    completed.clear()
                    continue
                if not isinstance(row, dict):
                    current = None
                    completed.clear()
                    cumulative = None
                    continue
                if source == 'codex':
                    payload = row.get('payload') or {}
                    if not isinstance(payload, dict):
                        continue
                    typ = payload.get('type')
                    if row.get('type') == 'event_msg' and typ == 'task_started':
                        if current is not None:
                            completed.clear()
                        current = {'base': cumulative, 'last': None, 'models': set(), 'tools': [], 'start': row.get('timestamp'), 'id': payload.get('turn_id'), 'direct': None, 'efforts': set(), 'first_count': not seen_count}
                    elif row.get('type') == 'response_item' and typ == 'message' and current is not None and payload.get('role') == 'user':
                        current['messages'] = current.get('messages', 0) + 1
                    elif row.get('type') == 'event_msg' and typ == 'user_message' and current is not None:
                        current['user_events'] = current.get('user_events', 0) + 1
                        if row.get('timestamp'):
                            current.setdefault('prompt', row['timestamp'])
                    elif row.get('type') == 'event_msg' and typ == 'item_completed' and current is not None:
                        item = payload.get('item')
                        if not isinstance(item, dict) or payload.get('turn_id') != current['id']:
                            continue
                        if item.get('type') == 'UserMessage':
                            prompt = _epoch(payload.get('started_at_ms'))
                            if prompt is not None:
                                current.setdefault('prompt', prompt)
                        elif item.get('type') == 'AgentMessage' and item.get('phase') == 'final_answer':
                            current['answer_start'] = _epoch(payload.get('started_at_ms'))
                            current['answer_end'] = _epoch(payload.get('completed_at_ms'))
                    elif row.get('type') == 'event_msg' and typ == 'turn_aborted':
                        completed.clear()
                        current = None
                        cumulative = None
                    elif row.get('type') == 'event_msg' and typ == 'stream_error' and current is not None:
                        current['retry_events'] = current.get('retry_events', 0) + 1
                    elif row.get('type') == 'turn_context' and current is not None:
                        model = payload.get('model')
                        if isinstance(model, str):
                            current['models'].add(model)
                        effort = payload.get('effort')
                        if isinstance(effort, str):
                            current['efforts'].add(effort)
                    elif row.get('type') == 'token_usage_record' and current is not None and current['id'] is not None and payload.get('turn_id') == current['id']:
                        usage = payload.get('turn_token_usage')
                        if isinstance(usage, dict):
                            current['direct'] = usage
                        model = payload.get('model')
                        if isinstance(model, str):
                            current['models'].add(model)
                    elif row.get('type') == 'response_item' and current is not None and typ in ('function_call', 'custom_tool_call'):
                        name = payload.get('name')
                        call_id = payload.get('call_id')
                        if isinstance(call_id, str) and call_id:
                            seen = current.setdefault('calls', set())
                            if call_id in seen:
                                continue
                            seen.add(call_id)
                        current['tools'].append(name if isinstance(name, str) else None)
                        if payload.get('status') not in ('failed', 'cancelled'):
                            agents.capture(current, name, payload.get('arguments'), call_id, payload.get('input'))
                    elif row.get('type') == 'response_item' and typ in ('function_call_output', 'custom_tool_call_output'):
                        agents.result(payload.get('call_id'), payload.get('output'), payload.get('status') == 'failed')
                    elif row.get('type') == 'event_msg' and typ == 'token_count':
                        info = payload.get('info') or {}
                        total = info.get('total_token_usage') if isinstance(info, dict) else None
                        if isinstance(total, dict):
                            if current is not None and current['first_count'] and cumulative is None and total == info.get('last_token_usage'):
                                current['base'] = {k: 0 for k, v in total.items() if _number(v)}
                            seen_count = True
                            cumulative = total
                            if current is not None:
                                current['last'] = total
                    elif row.get('type') == 'event_msg' and typ == 'task_complete' and current is not None:
                        if current['id'] is not None and payload.get('turn_id') != current['id']:
                            completed.clear()
                        else:
                            item = _codex_turn(current, row.get('timestamp'))
                            item['delegations'] = current.get('delegations', [])
                            messages = max(current.get('user_events', 0), current.get('messages', 0))
                            if messages:
                                item['user_messages'] = messages
                            item['_start'] = current.get('prompt', current['start'])
                            item['_end'] = row.get('timestamp')
                            item['_answer_start'] = current.get('answer_start')
                            item['_answer_end'] = current.get('answer_end')
                            if _number(payload.get('duration_ms')):
                                item['duration_ms'] = payload['duration_ms']
                            completed.append(item)
                        current = None
                else:
                    typ = row.get('type')
                    message = row.get('message') or {}
                    if not isinstance(message, dict):
                        continue
                    if typ == 'system' and row.get('subtype') == 'api_error' and current is not None and row.get('retryAttempt'):
                        current['retry_events'] = current.get('retry_events', 0) + 1
                    if typ == 'user':
                        content = message.get('content')
                        is_result = isinstance(content, list) and content and all(isinstance(x, dict) and x.get('type') == 'tool_result' for x in content)
                        if is_result:
                            for part in content:
                                agents.result(part.get('tool_use_id'), row.get('toolUseResult'), part.get('is_error'))
                        if not is_result and not (row.get('isMeta') and current is not None):
                            if current is not None:
                                completed.clear()
                            current = {'messages': {}, 'models': set(), 'tools': [], 'done': False, 'start': row.get('timestamp')}
                    elif typ == 'assistant' and current is not None:
                        model = message.get('model')
                        if isinstance(model, str):
                            current['models'].add(model)
                        msg_id = message.get('id')
                        usage = message.get('usage')
                        if isinstance(msg_id, str) and isinstance(usage, dict):
                            current['messages'][msg_id] = usage
                        content = message.get('content')
                        if isinstance(content, list):
                            for item in content:
                                if isinstance(item, dict) and item.get('type') == 'tool_use':
                                    # Streaming duplicates are keyed by tool call id.
                                    ident = item.get('id')
                                    if isinstance(ident, str) and not any(x[0] == ident for x in current['tools']):
                                        current['tools'].append((ident, item.get('name')))
                                        agents.capture(current, item.get('name'), item.get('input'), ident)
                        if message.get('stop_reason') == 'end_turn':
                            item = _claude_turn(current, row.get('timestamp'))
                            item['delegations'] = current.get('delegations', [])
                            item['user_messages'] = 1
                            item['_start'] = current.get('prompt', current['start'])
                            item['_end'] = row.get('timestamp')
                            item['_answer_start'] = current.get('answer_start')
                            item['_answer_end'] = current.get('answer_end')
                            completed.append(item)
                            current = None
    except (OSError, UnicodeError):
        return {}
    if (require_open and current is None) or len(completed) < turns:
        return {}
    result = {'source': source, 'scope': 'turn' if turns == 1 else 'task', 'turns': turns}
    result.update(aggregate(completed))
    result["tool_counts"] = dict(Counter(name for t in completed for name in t.get("tools", [])))
    for key in ('user_messages', 'input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_creation_tokens', 'reasoning_output_tokens', 'total_tokens', 'duration_ms', 'tool_calls'):
        if all(key in item for item in completed):
            result[key] = sum(item[key] for item in completed)
    result.update(_timing(completed))
    for key in ('subagent_calls', 'retry_events'):
        observed = sum(item.get(key, 0) for item in completed)
        if observed:
            result[key] = observed
    efforts = {value for item in completed for value in item.get('efforts', [])}
    if len(efforts) == 1:
        result['effort'] = next(iter(efforts))
    for key in ('models', 'tools'):
        values = sorted({value for item in completed for value in item.get(key, [])})
        if values:
            result[key] = values
    return result if len(result) > 3 else {}


def _codex_turn(turn, end):
    result = {'models': turn['models'], 'efforts': turn['efforts'], 'tool_calls': len(turn['tools']), 'tools': [x for x in turn['tools'] if x]}
    result['subagent_calls'] = sum(name == 'spawn_agent' for name in turn['tools'])
    result['retry_events'] = turn.get('retry_events', 0)
    base, last = turn['base'], turn['last']
    if base is not None and last is not None:
        for key in ('input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_write_input_tokens', 'reasoning_output_tokens', 'total_tokens'):
            if _number(base.get(key)) and _number(last.get(key)) and last[key] >= base[key]:
                result['cache_creation_tokens' if key == 'cache_write_input_tokens' else key] = last[key] - base[key]
    if turn['direct'] is not None:
        for key in ('input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_write_input_tokens', 'reasoning_output_tokens', 'total_tokens'):
            value = turn['direct'].get(key)
            dest = 'cache_creation_tokens' if key == 'cache_write_input_tokens' else key
            if _number(value):
                result[dest] = value
            else:
                result.pop(dest, None)
    duration = _duration(turn['start'], end)
    if duration is not None:
        result['duration_ms'] = duration
    return result


def _epoch(ms):
    if type(ms) is int and ms >= 0:
        try:
            return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)
        except OverflowError:
            pass
    return None


def _time(value):
    try:
        if not isinstance(value, datetime):
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value if value.utcoffset() is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _timing(completed):
    """Use only the selected completed work, independent of when APR runs."""
    first = previous = None
    for turn in completed:
        start, end = _time(turn['_start']), _time(turn['_end'])
        if start is None or end is None or end < start or (previous is not None and start < previous):
            return {}
        first = first or start
        previous = end

    # Older logs and Claude may only expose the final turn boundary.
    finish = turn.get('_answer_end')
    if finish is None or not start <= finish <= end:
        finish = end
    timing = {'completion_ms': (finish - first) // timedelta(milliseconds=1)}
    answer = turn.get('_answer_start')
    if answer is not None and start <= answer <= finish:
        timing['answer_start_ms'] = (answer - first) // timedelta(milliseconds=1)
    return timing


def _duration(start_value, end):
    start, finish = _time(start_value), _time(end)
    if start is not None and finish is not None and finish >= start:
        return (finish - start) // timedelta(milliseconds=1)
    return None


def _claude_turn(turn, end):
    result = {'models': turn['models'], 'tool_calls': len(turn['tools']), 'tools': [name for _, name in turn['tools'] if isinstance(name, str)]}
    result['subagent_calls'] = sum(name in ('Task', 'Agent') for name in result['tools'])
    result['retry_events'] = turn.get('retry_events', 0)
    messages = list(turn['messages'].values())
    for src, dest in (('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'), ('cache_read_input_tokens', 'cached_input_tokens'), ('cache_creation_input_tokens', 'cache_creation_tokens')):
        if messages and all(_number(x.get(src)) for x in messages):
            result[dest] = sum(x[src] for x in messages)
    components = ('input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_creation_tokens')
    if all(k in result for k in components):
        result['total_tokens'] = sum(result[k] for k in components)
    duration = _duration(turn['start'], end)
    if duration is not None:
        result['duration_ms'] = duration
    return result

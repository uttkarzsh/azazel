-- usage: sqlite3 -header -column azazel.db < sql/queries.sql

-- 1. Tokens per task, most expensive first
select t.issue_number                              as issue,
       t.mode,
       t.status,
       count(r.id)                                 as runs,
       sum(r.prompt_tokens + r.completion_tokens)  as tokens
from tasks t
join runs r on r.task_id = t.id
group by t.id
order by tokens desc
limit 20;

-- 2. Average steps, tokens and seconds per mode (finished runs only)
select t.mode,
       count(*)                                                      as runs,
       round(avg(r.steps), 1)                                        as avg_steps,
       round(avg(r.prompt_tokens + r.completion_tokens))             as avg_tokens,
       round(avg(unixepoch(r.finished_at) - unixepoch(r.started_at))) as avg_seconds
from runs r
join tasks t on t.id = r.task_id
where r.status = 'done'
group by t.mode;

-- 3. Runs that did not finish, newest first
select t.issue_number as issue, r.status, r.steps, r.started_at, substr(r.error, 1, 80) as error
from runs r
join tasks t on t.id = r.task_id
where r.status in ('step_limit', 'budget', 'error')
order by r.started_at desc
limit 20;

-- 4. Most used tools
select json_extract(call.value, '$.function.name') as tool,
       count(*)                                    as calls,
       count(distinct m.run_id)                    as runs
from messages m, json_each(m.body, '$.tool_calls') as call
where json_extract(m.body, '$.role') = 'assistant'
group by tool
order by calls desc;

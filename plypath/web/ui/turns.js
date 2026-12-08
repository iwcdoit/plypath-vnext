// Epochs already identify user instructions. This is a read model, not a second
// scheduler or an inferred business-completion state.
export function groupTurns(detail) {
  const {task, messages = [], runs = [], deliveries = [], actions = []} = detail;
  const epochs = [...new Set([...messages, ...runs].map(item => item.epoch))].sort((a,b) => a-b);
  return epochs.map(epoch => {
    const executions = runs.filter(run => run.epoch === epoch);
    const owners = executions.filter(run => run.purpose === 'owner');
    const output = deliveries.filter(item => owners.some(run => run.id === item.run_id)).at(-1);
    const last = owners.at(-1);
    const active = executions.some(run => ['queued','starting','running'].includes(run.state));
    const pending = actions.some(action => action.epoch === epoch && action.state === 'pending');
    const current = epoch === task.epoch;
    const unfinished = output?.outstanding_work?.some(item => item.required && item.state !== 'resolved');
    let state = active ? 'running' : output ? output.partial ? 'partial' : unfinished ? 'stage_saved' : 'delivered'
      : last?.state === 'cancelled' ? 'cancelled' : last?.error ? 'interrupted' : 'open';
    if (pending) state = 'waiting_human';
    if (current && task.status === 'cancelled') state = active ? 'cancelling' : 'cancelled';
    if (current && task.status === 'completed') state = 'completed';
    const delegations = (detail.delegations || []).filter(item => item.epoch === epoch);
    const requiredOutstanding = active || delegations.some(item => ['queued','running','returned'].includes(item.state));
    return {
      epoch, current, state, active, owners, executions, output, delegations,
      pending, requiredOutstanding,
      messages: messages.filter(message => message.epoch === epoch),
    };
  });
}

export function visibleReply(run, events, delivery) {
  const relevant = events.filter(event => event.run_id === run.id);
  const final = relevant.filter(event => event.kind === 'agent.text_final').at(-1);
  const messages = relevant.filter(event => event.kind === 'agent.text_delta' && event.payload.text);
  if (final && (!delivery || delivery.summary.includes(final.payload.text)))
    return {text: final.payload.text, progress: messages, source: 'native_final'};
  const declared = messages.filter(event => ['final_answer','final'].includes(event.payload.phase)).at(-1);
  if (declared && (!delivery || delivery.summary.includes(declared.payload.text)))
    return {text: declared.payload.text, progress: messages.filter(e => e !== declared), source:'native_final'};
  // Codex exec does not always expose a phase. Show its latest complete message
  // as "latest reply", retaining all earlier replies and the untouched delivery.
  if (delivery && messages.length && messages.every(event => event.payload.item_id)) {
    const saved = messages.slice().reverse().find(event =>
      delivery.summary.trim().endsWith(event.payload.text.trim()));
    return {text: saved?.payload.text || delivery.summary,
      progress: messages.filter(event=>event!==saved), source:'latest_reply'};
  }
  if (delivery) return {text: delivery.summary || '', progress: messages, source:'delivery'};
  return {
    text: messages.map(event => event.payload.text).join('\n\n'),
    progress: [], source: delivery ? 'delivery' : 'stream',
  };
}

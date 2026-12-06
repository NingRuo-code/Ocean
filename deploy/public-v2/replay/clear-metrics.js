function replayEffortNote(record, failed) {
  if (!record) return failed ? '读取失败，请重试。' : '正在读取当天数据…';
  const e = record.evidence;
  if (Number.isFinite(e?.reported_hours))
    return '有记录船只的捕捞时间之和；1 船作业 1 小时 = 1 船·小时。';
  if (record.status === 'unknown') return '数据已读取，该日圈内没有记录；不代表没有捕捞。';
  return record.reason || '该日暂无数据。';
}

function replayFrontNote(front) {
  if (front?.status !== 'available') return '';
  return '圈内平均海温梯度；数值越大，温度变化越陡。';
}

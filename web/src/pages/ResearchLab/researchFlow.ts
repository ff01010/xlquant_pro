import type {
  FactorDataset,
  FactorDefinition,
  LabelSchema,
  ModelVersion,
  PredictionQualityRecord,
} from './workbenchApi';

export function canPublishAsset(status: string): boolean {
  return status === 'draft' || status === 'validated';
}

export function modelSourceForFactor(factor: FactorDefinition, schema?: LabelSchema): string {
  const positiveLabel = schema?.labels[0]?.label_id ?? 'UP';
  const otherLabel = schema?.labels[1]?.label_id ?? positiveLabel;
  return `INPUT_CONTRACT = {
  'timeframe': '1d',
  'missingPolicy': 'skip_signal',
  'features': {
    'factor_value': {'source': 'factor:${factor.factor_key}:${factor.version}'}
  }
}

def predict(features):
  return '${positiveLabel}' if features['factor_value'] > 0 else '${otherLabel}'`;
}

export function compatibleFactorDatasets(
  model: ModelVersion | undefined,
  datasets: FactorDataset[],
): FactorDataset[] {
  if (!model?.factor_definition_id) return [];
  return datasets.filter(
    item => item.status === 'generated' && item.factor_definition_id === model.factor_definition_id,
  );
}

export function evaluationPayload(
  records: PredictionQualityRecord[],
  truths: Record<string, string>,
): Array<{ signal_id: string; actual_label_id: string }> {
  return records
    .filter(record => record.evaluation_status === 'pending' && truths[record.signal_id])
    .map(record => ({ signal_id: record.signal_id, actual_label_id: truths[record.signal_id] }));
}

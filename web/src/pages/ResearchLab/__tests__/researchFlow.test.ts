import { describe, expect, it } from 'vitest';

import type {
  FactorDataset,
  FactorDefinition,
  LabelSchema,
  ModelVersion,
  PredictionQualityRecord,
} from '../workbenchApi';
import {
  canPublishAsset,
  compatibleFactorDatasets,
  evaluationPayload,
  modelSourceForFactor,
} from '../researchFlow';

describe('research flow', () => {
  it('allows validated models to be published', () => {
    expect(canPublishAsset('draft')).toBe(true);
    expect(canPublishAsset('validated')).toBe(true);
    expect(canPublishAsset('published')).toBe(false);
  });

  it('builds model source from the selected factor and label pool', () => {
    const factor = {
      factor_key: 'momentum_20',
      version: 2,
    } as FactorDefinition;
    const schema = {
      labels: [{ label_id: 'UP' }, { label_id: 'DOWN' }],
    } as LabelSchema;

    const source = modelSourceForFactor(factor, schema);

    expect(source).toContain("factor:momentum_20:2");
    expect(source).toContain("return 'UP'");
    expect(source).toContain("else 'DOWN'");
  });

  it('only offers factor datasets compatible with the selected model', () => {
    const model = { factor_definition_id: 'factor-1' } as ModelVersion;
    const datasets = [
      { factor_value_dataset_id: 'a', factor_definition_id: 'factor-1', status: 'generated' },
      { factor_value_dataset_id: 'b', factor_definition_id: 'factor-2', status: 'generated' },
      { factor_value_dataset_id: 'c', factor_definition_id: 'factor-1', status: 'draft' },
    ] as FactorDataset[];

    expect(compatibleFactorDatasets(model, datasets).map(item => item.factor_value_dataset_id)).toEqual(['a']);
  });

  it('submits truth only for selected pending predictions', () => {
    const records = [
      { signal_id: 'pending', evaluation_status: 'pending' },
      { signal_id: 'settled', evaluation_status: 'settled' },
      { signal_id: 'empty', evaluation_status: 'pending' },
    ] as PredictionQualityRecord[];

    expect(evaluationPayload(records, { pending: 'UP', settled: 'DOWN' })).toEqual([
      { signal_id: 'pending', actual_label_id: 'UP' },
    ]);
  });
});

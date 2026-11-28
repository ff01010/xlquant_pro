import { api } from '@/api/client';

const root = '/api/v1/ashare-research/signal-assets';

export type LabelItem = {
  label_id: string;
  display_name: string;
  description: string;
};

export type LabelSchema = {
  label_schema_id: string;
  schema_key: string;
  version: number;
  display_name: string;
  labels: LabelItem[];
  status: string;
};

export type ActionPolicy = {
  action_policy_id: string;
  policy_key: string;
  version: number;
  display_name: string;
  label_schema_id: string;
  mappings: Record<string, 'long' | 'short' | 'flat'>;
  status: string;
};

export type ModelVersion = {
  model_version_id: string;
  model_key: string;
  version: number;
  display_name: string;
  label_schema_id: string;
  factor_definition_id: string | null;
  input_contract: Record<string, unknown>;
  status: string;
};

export type FactorDefinition = {
  factor_definition_id: string;
  factor_key: string;
  version: number;
  display_name: string;
  formula: string | null;
  formula_hash: string;
  source_type: 'formula' | 'python';
  source_code: string | null;
  source_hash: string | null;
  description: string;
  tags: string[];
  entrypoint: string | null;
  input_contract: Record<string, unknown>;
  parameter_schema: Record<string, unknown>;
  output_contract: Record<string, unknown>;
  runtime_id: string;
  import_batch_id: string | null;
  timeframe: string;
  required_window: number;
  status: string;
  validation_report: Record<string, unknown>;
  created_at: string;
  published_at: string | null;
};

export type FactorImportItem = {
  import_item_id: string | null;
  item_index: number;
  factor_key: string | null;
  display_name: string | null;
  source_type: 'formula' | 'python' | null;
  source_path: string | null;
  source_hash: string | null;
  status: 'imported' | 'duplicate' | 'conflict' | 'failed';
  factor_definition_id: string | null;
  error_code: string | null;
  error_message: string | null;
};

export type FactorImportBatch = {
  import_batch_id: string;
  filename: string;
  archive_hash: string;
  status: 'processing' | 'completed' | 'partial_failed' | 'failed';
  item_count: number;
  imported_count: number;
  duplicate_count: number;
  failed_count: number;
  created_at: string;
  completed_at: string | null;
  items: FactorImportItem[];
};

export type FactorImportPayload = {
  factor_key: string;
  display_name: string;
  description: string;
  tags: string[];
  source_type: 'formula' | 'python';
  source_code: string;
  required_window: number;
  timeframe: string;
  input_contract: Record<string, unknown>;
  parameter_schema: Record<string, unknown>;
  output_contract: Record<string, unknown>;
  runtime_id: string;
  visibility: 'private' | 'team';
};

export type FactorDataset = {
  factor_value_dataset_id: string;
  dataset_key: string;
  display_name: string;
  factor_definition_id: string;
  instrument: string;
  timeframe: string;
  start_date: string;
  end_date: string;
  record_count: number;
  status: string;
};

export type FactorValue = {
  factor_time: string;
  available_at: string;
  factor_value: number | null;
  quality_status: string;
};

export type FactorPricePreview = FactorValue & {
  open_price: number | null;
  high_price: number | null;
  low_price: number | null;
  close_price: number | null;
  volume: number | null;
};

export type PredictionDataset = {
  prediction_dataset_id: string;
  dataset_key: string;
  display_name: string;
  model_version_id: string;
  label_schema_id: string;
  factor_value_dataset_id: string | null;
  timeframe: string;
  record_count: number;
  status: string;
};

export type SignalDataset = {
  signal_dataset_id: string;
  dataset_key: string;
  display_name: string;
  prediction_dataset_id: string;
  action_policy_id: string;
  record_count: number;
  status: string;
  manifest: Record<string, unknown>;
};

export type BacktestLink = {
  backtest_instance_id: string;
  backtest_run_id: string;
  signal_dataset_id: string;
  signal_dataset_version: number;
  signal_dataset_name: string | null;
  snapshot_hash: string;
  status: string;
  performance_summary: Record<string, unknown>;
  updated_at: string;
};

export type Metrics = {
  total_count: number;
  predicted_count: number;
  evaluated_count: number;
  pending_count: number;
  unresolved_count: number;
  accuracy: number | null;
  macro_precision: number | null;
  macro_recall: number | null;
  macro_f1: number | null;
  weighted_f1: number | null;
  labels: Array<{
    label_id: string;
    precision: number | null;
    recall: number | null;
    f1: number | null;
    support: number;
  }>;
  confusion_matrix: Array<{
    actual_label_id: string;
    counts: Record<string, number>;
  }>;
  trend: Array<{
    period: string;
    evaluated_count: number;
    accuracy: number | null;
    macro_f1: number | null;
  }>;
  records: PredictionQualityRecord[];
};

export type PredictionQualityRecord = {
  signal_id: string;
  instrument: string;
  signal_time: string;
  available_at: string;
  effective_at: string;
  predicted_label_id: string | null;
  actual_label_id: string | null;
  quality_status: string;
  evaluation_status: 'pending' | 'settled' | 'unresolved';
  is_correct: boolean | null;
  unresolved_reason: string | null;
};

export type SignalRecord = {
  signal_id: string;
  instrument: string;
  timeframe: string;
  signal_time: string;
  available_at: string;
  effective_at: string;
  sequence: number;
  predicted_label_id: string;
  action: 'long' | 'short' | 'flat';
  model_version_id: string;
  source_hash: string;
  diagnostic: Record<string, unknown>;
};

export const getLabelSchemas = async () => (await api.get<LabelSchema[]>(`${root}/label-schemas`)).data;
export const createLabelSchema = async (payload: Record<string, unknown>) => (await api.post<LabelSchema>(`${root}/label-schemas`, payload)).data;
export const publishLabelSchema = async (id: string) => (await api.post(`${root}/label-schemas/${id}/publish`)).data;

export const getActionPolicies = async () => (await api.get<ActionPolicy[]>(`${root}/action-policies`)).data;
export const createActionPolicy = async (payload: Record<string, unknown>) => (await api.post<ActionPolicy>(`${root}/action-policies`, payload)).data;
export const publishActionPolicy = async (id: string) => (await api.post(`${root}/action-policies/${id}/publish`)).data;

export const getModelVersions = async () => (await api.get<ModelVersion[]>(`${root}/model-versions`)).data;
export const createModelVersion = async (payload: Record<string, unknown>) => (await api.post<ModelVersion>(`${root}/model-versions`, payload)).data;
export const publishModelVersion = async (id: string) => (await api.post(`${root}/model-versions/${id}/publish`)).data;

export const getFactorDefinitions = async () => (await api.get<FactorDefinition[]>(`${root}/factor-definitions`)).data;
export const createFactorDefinition = async (payload: Record<string, unknown>) => (await api.post<FactorDefinition>(`${root}/factor-definitions`, payload)).data;
export const publishFactorDefinition = async (id: string) => (await api.post(`${root}/factor-definitions/${id}/publish`)).data;
export const archiveFactorDefinition = async (id: string) => (await api.post<FactorDefinition>(`${root}/factor-definitions/${id}/archive`)).data;
export const getFactorDefinition = async (id: string) => (await api.get<FactorDefinition>(`${root}/factor-definitions/${id}`)).data;
export const importSingleFactor = async (payload: FactorImportPayload) => (
  await api.post<{ item: FactorImportItem }>(`${root}/factor-imports`, payload)
).data;
export const importFactorBatch = async (file: File, onProgress?: (percent: number) => void) => {
  const body = new FormData();
  body.append('file', file);
  return (await api.post<FactorImportBatch>(`${root}/factor-import-batches`, body, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: event => {
      if (event.total) onProgress?.(Math.round((event.loaded / event.total) * 100));
    },
  })).data;
};
export const getFactorImportBatches = async () => (
  await api.get<FactorImportBatch[]>(`${root}/factor-import-batches`)
).data;
export const getFactorImportBatch = async (id: string) => (
  await api.get<FactorImportBatch>(`${root}/factor-import-batches/${id}`)
).data;

export const getFactorDatasets = async () => (await api.get<FactorDataset[]>(`${root}/factor-value-datasets`)).data;
export const computeFactorValues = async (payload: Record<string, unknown>) => (await api.post<FactorDataset>(`${root}/factor-value-datasets`, payload)).data;
export const getFactorValues = async (id: string) => (await api.get<FactorValue[]>(`${root}/factor-value-datasets/${id}/records`)).data;
export const getFactorPricePreview = async (id: string) => (await api.get<FactorPricePreview[]>(`${root}/factor-value-datasets/${id}/price-preview`)).data;

export const getPredictionDatasets = async () => (await api.get<PredictionDataset[]>(`${root}/prediction-datasets`)).data;
export const createPredictionDataset = async (payload: Record<string, unknown>) => (await api.post<PredictionDataset>(`${root}/prediction-datasets`, payload)).data;
export const runPredictionDataset = async (id: string, payload: Record<string, unknown>) => (await api.post(`${root}/prediction-datasets/${id}/run`, payload)).data;
export const setPredictionEvaluations = async (id: string, payload: Record<string, unknown>) => (await api.post(`${root}/prediction-datasets/${id}/evaluations`, payload)).data;
export const getMetrics = async (id: string) => (await api.get<Metrics>(`${root}/prediction-datasets/${id}/metrics`)).data;

export const getSignalDatasets = async () => (await api.get<SignalDataset[]>(`${root}/signal-datasets`)).data;
export const createSignalDataset = async (payload: Record<string, unknown>) => (await api.post<SignalDataset>(`${root}/signal-datasets`, payload)).data;
export const getSignalRecords = async (id: string) => (await api.get<SignalRecord[]>(`${root}/signal-datasets/${id}/records`)).data;
export const getBacktestLinks = async () => (await api.get<BacktestLink[]>(`${root}/backtest-links`)).data;

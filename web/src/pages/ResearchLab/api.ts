import { api } from '@/api/client';

export type FactorDefinition = { factor_definition_id: string; display_name: string; formula: string; required_window: number; status: string };
export type FactorDataset = { factor_value_dataset_id: string; display_name: string; instrument: string; record_count: number; status: string };
export type FactorValue = { factor_time: string; factor_value: number | null; quality_status: string };
export type PredictionDataset = { prediction_dataset_id: string; display_name: string; record_count: number; status: string };
export type Metrics = { evaluated_count: number; accuracy: number | null; macro_f1: number | null; weighted_f1: number | null; labels: Array<{ label_id: string; precision: number | null; recall: number | null; f1: number | null; support: number }> };

const root = '/api/v1/ashare-research/signal-assets';
export const getFactorDefinitions = async () => (await api.get<FactorDefinition[]>(`${root}/factor-definitions`)).data;
export const getFactorDatasets = async () => (await api.get<FactorDataset[]>(`${root}/factor-value-datasets`)).data;
export const getFactorValues = async (id: string) => (await api.get<FactorValue[]>(`${root}/factor-value-datasets/${id}/records`)).data;
export const getPredictionDatasets = async () => (await api.get<PredictionDataset[]>(`${root}/prediction-datasets`)).data;
export const getMetrics = async (id: string) => (await api.get<Metrics>(`${root}/prediction-datasets/${id}/metrics`)).data;

import type { MyTenderItem, TenderUploadResult } from '@/api';

/**
 * A list row carries the upload-contract fields verbatim (GET /tenders/mine
 * mirrors TenderUploadResult), so opening a tender hydrates the pipeline
 * context with backend data only - no fabrication, no second round-trip.
 */
export function toUploadResult(item: MyTenderItem): TenderUploadResult {
  return {
    pipeline_id: item.pipeline_id,
    stage: item.stage,
    tender_id: item.pipeline_id,
    source_document_id: item.source_document_id ?? '',
    title: item.title,
    auftraggeber: item.auftraggeber,
    position_count: item.position_count,
    trade_package_count: item.trade_package_count,
    price_status: item.price_status as TenderUploadResult['price_status'],
    onlv_version: item.onlv_version,
  };
}

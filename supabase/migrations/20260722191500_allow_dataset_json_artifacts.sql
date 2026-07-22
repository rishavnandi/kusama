update storage.buckets
set allowed_mime_types = array[
  'text/csv',
  'application/csv',
  'application/vnd.apache.parquet',
  'application/octet-stream',
  'application/json'
]
where id = 'datasets';

from django.db import models
import uuid
import json


class DataSession(models.Model):
    """
    Stores metadata for one user upload session.
    The actual data is held in the Django session (for small files)
    or as a temp file path (for larger ones). The operation log
    is persisted here so it survives across requests.
    """
    session_key = models.CharField(max_length=64, db_index=True)
    uid = models.UUIDField(default=uuid.uuid4, unique=True)

    original_filename = models.CharField(max_length=255)
    file_format = models.CharField(max_length=10, default='csv')  # csv | json | tsv
    separator = models.CharField(max_length=5, default=',')

    # Comma-separated list of original column names
    original_headers = models.TextField(default='')
    # Comma-separated list of currently visible columns
    visible_headers = models.TextField(default='')

    # JSON array of operation log entries: [{op, description, timestamp}]
    operation_log = models.TextField(default='[]')

    row_count_original = models.IntegerField(default=0)
    row_count_current = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def get_headers(self):
        return [h for h in self.original_headers.split(',') if h]

    def set_headers(self, headers):
        self.original_headers = ','.join(headers)

    def get_visible(self):
        return [h for h in self.visible_headers.split(',') if h]

    def set_visible(self, cols):
        self.visible_headers = ','.join(cols)

    def get_log(self):
        try:
            return json.loads(self.operation_log)
        except Exception:
            return []

    def add_log(self, op_name, description):
        from django.utils import timezone
        log = self.get_log()
        log.append({
            'op': op_name,
            'description': description,
            'timestamp': timezone.now().isoformat(),
        })
        self.operation_log = json.dumps(log)

    def __str__(self):
        return f"{self.original_filename} ({self.session_key[:8]})"


class OperationHistory(models.Model):
    """
    Detailed, reversible log of every transform applied in a session.
    Each entry stores the op type, params, and a before-snapshot row count
    so the UI can display a full audit trail.
    """
    session = models.ForeignKey(DataSession, on_delete=models.CASCADE, related_name='operations')
    op_type = models.CharField(max_length=50)
    params = models.JSONField(default=dict)
    description = models.CharField(max_length=512)
    rows_affected = models.IntegerField(default=0)
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['applied_at']

    def __str__(self):
        return f"[{self.op_type}] {self.description}"
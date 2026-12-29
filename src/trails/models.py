"""Trails and points of interest (dados.gov.pt sync target)."""

from __future__ import annotations

from django.db import models

from tenancy.models import TenantScopedModel


class Trail(TenantScopedModel):
    source_ref = models.CharField(max_length=128)
    name = models.CharField(max_length=200)
    difficulty = models.CharField(max_length=32, blank=True, default='')
    distance_km = models.FloatField(null=True, blank=True)
    shape = models.CharField(max_length=32, blank=True, default='')
    duration_min = models.PositiveIntegerField(null=True, blank=True)
    description_pt = models.TextField(blank=True, default='')
    description_en = models.TextField(blank=True, default='')
    gpx_url = models.CharField(max_length=500, blank=True, default='')
    kml_url = models.CharField(max_length=500, blank=True, default='')
    map_image_url = models.CharField(max_length=500, blank=True, default='')
    leaflet_url = models.CharField(max_length=500, blank=True, default='')
    start_lat = models.FloatField(null=True, blank=True)
    start_lon = models.FloatField(null=True, blank=True)
    waypoints = models.JSONField(default=list, blank=True)
    geojson = models.JSONField(default=dict, blank=True)

    STATUS_UNKNOWN = ''
    STATUS_CLOSED = 'closed'
    STATUS_MAINTENANCE = 'maintenance'
    # Not on the official closures list when we last read it. Not "open": the
    # list is all we know.
    STATUS_NOT_LISTED = 'not_listed'
    STATUS_CHOICES = [
        (STATUS_UNKNOWN, 'Unknown'),
        (STATUS_CLOSED, 'Closed'),
        (STATUS_MAINTENANCE, 'Open, under maintenance'),
        (STATUS_NOT_LISTED, 'Not listed as closed'),
    ]
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, blank=True, default=STATUS_UNKNOWN,
    )
    status_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['name']
        unique_together = [('island', 'source_ref')]

    def __str__(self) -> str:
        return self.name


class TrailStage(TenantScopedModel):
    trail = models.ForeignKey(Trail, on_delete=models.CASCADE, related_name='stages')
    name = models.CharField(max_length=200)
    sequence = models.PositiveIntegerField(default=1)
    geojson = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['sequence']

    def __str__(self) -> str:
        return f'{self.trail.name} — {self.name}'


class POI(TenantScopedModel):
    source_ref = models.CharField(max_length=128)
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=64, blank=True, default='')
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        ordering = ['name']
        unique_together = [('island', 'source_ref')]
        verbose_name = 'POI'
        verbose_name_plural = 'POIs'

    def __str__(self) -> str:
        return self.name

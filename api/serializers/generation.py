from rest_framework import serializers

from api.models import GenerationRun


class GenerationRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = GenerationRun
        fields = [
            "id",
            "semester",
            "status",
            "mode",
            "params",
            "progress",
            "stage",
            "result",
            "error",
            "created_at",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields

from rest_framework import serializers

from api.models import ScheduleVersion


class ScheduleVersionSerializer(serializers.ModelSerializer):
    lesson_count = serializers.SerializerMethodField()

    class Meta:
        model = ScheduleVersion
        fields = [
            "id",
            "semester",
            "number",
            "source",
            "run",
            "mode",
            "seed",
            "metrics",
            "comment",
            "is_published",
            "published_at",
            "created_at",
            "lesson_count",
        ]
        read_only_fields = fields

    def get_lesson_count(self, obj) -> int:
        return len(obj.lessons or [])

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.services.generator import ScheduleGenerator


class GenerateScheduleView(APIView):
    def post(self, request):
        return Response(
            ScheduleGenerator(request.data.get("semester_id")).generate(),
            status=status.HTTP_200_OK,
        )

from rest_framework import serializers

from patrol_backend.utils.timezone_utils import get_user_timezone_from_request, to_user_timezone

from .models import VehicleJob, VehicleJobPhoto


def _abs_media_url(file_field, request):
    if not file_field:
        return None
    try:
        url = file_field.url
    except ValueError:
        return None
    if request:
        return request.build_absolute_uri(url)
    return url


def _fmt_dt(dt, request, location_id=None):
    if not dt:
        return None
    user_tz = get_user_timezone_from_request(request, location_id=location_id)
    local = to_user_timezone(dt, user_tz)
    if not local:
        return None
    return local.isoformat()


def _user_name(user):
    if not user:
        return ""
    return getattr(user, "name", None) or getattr(user, "username", None) or str(user.id)


class VehicleJobPhotoSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()
    uploaded_at = serializers.SerializerMethodField()

    class Meta:
        model = VehicleJobPhoto
        fields = ["id", "stage", "file_url", "uploaded_at"]

    def get_file_url(self, obj):
        return _abs_media_url(obj.image, self.context.get("request"))

    def get_uploaded_at(self, obj):
        job = getattr(obj, "job", None)
        location_id = getattr(job, "location_id", None) if job else None
        return _fmt_dt(obj.uploaded_at, self.context.get("request"), location_id=location_id)


class VehicleJobSerializer(serializers.ModelSerializer):
    site_name = serializers.SerializerMethodField()
    location_name = serializers.SerializerMethodField()
    checkin_by_name = serializers.SerializerMethodField()
    checkout_by_name = serializers.SerializerMethodField()
    checkin_at = serializers.SerializerMethodField()
    checkout_at = serializers.SerializerMethodField()
    photos = serializers.SerializerMethodField()
    checkin_photos = serializers.SerializerMethodField()
    checkout_photos = serializers.SerializerMethodField()
    checkin_photo_count = serializers.SerializerMethodField()
    checkout_photo_count = serializers.SerializerMethodField()

    class Meta:
        model = VehicleJob
        fields = [
            "id",
            "location",
            "location_name",
            "site",
            "site_name",
            "vehicle_number",
            "customer_name",
            "phone",
            "checkin_remarks",
            "checkout_remarks",
            "status",
            "checkin_at",
            "checkin_by",
            "checkin_by_name",
            "checkout_at",
            "checkout_by",
            "checkout_by_name",
            "photos",
            "checkin_photos",
            "checkout_photos",
            "checkin_photo_count",
            "checkout_photo_count",
        ]

    def get_site_name(self, obj):
        return getattr(obj.site, "name", "") or ""

    def get_location_name(self, obj):
        return getattr(obj.location, "name", "") or ""

    def get_checkin_by_name(self, obj):
        return _user_name(obj.checkin_by)

    def get_checkout_by_name(self, obj):
        return _user_name(obj.checkout_by)

    def get_checkin_at(self, obj):
        return _fmt_dt(obj.checkin_at, self.context.get("request"), location_id=obj.location_id)

    def get_checkout_at(self, obj):
        return _fmt_dt(obj.checkout_at, self.context.get("request"), location_id=obj.location_id)

    def _photos(self, obj, stage=None):
        rows = list(obj.photos.all())
        if stage:
            rows = [p for p in rows if p.stage == stage]
        return VehicleJobPhotoSerializer(rows, many=True, context=self.context).data

    def get_photos(self, obj):
        return self._photos(obj)

    def get_checkin_photos(self, obj):
        return self._photos(obj, VehicleJobPhoto.STAGE_CHECKIN)

    def get_checkout_photos(self, obj):
        return self._photos(obj, VehicleJobPhoto.STAGE_CHECKOUT)

    def get_checkin_photo_count(self, obj):
        return sum(1 for p in obj.photos.all() if p.stage == VehicleJobPhoto.STAGE_CHECKIN)

    def get_checkout_photo_count(self, obj):
        return sum(1 for p in obj.photos.all() if p.stage == VehicleJobPhoto.STAGE_CHECKOUT)

"""v5 assignment serializers — live AssignmentSerializer plus posted site_id."""

from rest_framework import serializers

from scheduler.daily_site import clear_daily_sites, fill_daily_sites, posted_site_for_assignment
from scheduler.serializers import AssignmentSerializer


class AssignmentSerializerV5(AssignmentSerializer):
    site_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    date = serializers.DateField(write_only=True, required=False, allow_null=True)
    posted_site_id = serializers.SerializerMethodField()
    posted_site_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    modified_by_name = serializers.SerializerMethodField()
    edited_by_name = serializers.SerializerMethodField()

    @staticmethod
    def _user_display_name(user):
        if not user:
            return None
        return (getattr(user, "name", None) or "").strip() or getattr(user, "email", None)

    def get_created_by_name(self, obj):
        return self._user_display_name(getattr(obj, "created_by", None) if getattr(obj, "created_by_id", None) else None)

    def get_modified_by_name(self, obj):
        return self._user_display_name(getattr(obj, "modified_by", None) if getattr(obj, "modified_by_id", None) else None)

    def get_edited_by_name(self, obj):
        return self._user_display_name(getattr(obj, "edited_by", None) if getattr(obj, "edited_by_id", None) else None)

    def get_posted_site_id(self, obj):
        site_id, _ = self._posted(obj)
        return site_id

    def get_posted_site_name(self, obj):
        _, name = self._posted(obj)
        return name

    def validate(self, data):
        if self.instance:
            data.setdefault("guard", self.instance.guard)
            data.setdefault("start_date", self.instance.start_date)
            data.setdefault("end_date", self.instance.end_date)
            data.setdefault("location", self.instance.location)
            data.setdefault("shift", self.instance.shift)
        data = super().validate(data)

        from patrol_backend.utils.consecutive_work import (
            ConsecutiveWorkLimitExceeded,
            assert_consecutive_work_range,
        )
        from patrol_backend.utils.site_shift_headcount import (
            SiteShiftRoleCapExceeded,
            assert_headcount_range,
        )

        guard = data.get("guard")
        start_date = data.get("start_date")
        end_date = data.get("end_date")
        location = data.get("location")
        shift = data.get("shift")
        location_id = getattr(location, "id", None) or getattr(shift, "location_id", None)
        site_id = data.get("site_id")
        if guard and start_date and end_date:
            try:
                assert_consecutive_work_range(
                    guard,
                    start_date,
                    end_date,
                    location_id=location_id,
                    site_id=site_id,
                    exclude_assignment_id=getattr(self.instance, "id", None),
                )
            except ConsecutiveWorkLimitExceeded as exc:
                raise serializers.ValidationError(exc.as_serializer_error())

        # Phase 3: site+shift+role headcount (skip when no site_id / no caps configured).
        if guard and shift and site_id and start_date and end_date:
            try:
                assert_headcount_range(
                    site_id=site_id,
                    shift_id=getattr(shift, "id", shift),
                    start_date=start_date,
                    end_date=end_date,
                    role=getattr(guard, "role", "") or "",
                    extra=1,
                    exclude_guard_id=getattr(guard, "id", None),
                    only_date=data.get("date"),
                )
            except SiteShiftRoleCapExceeded as exc:
                raise serializers.ValidationError(exc.as_serializer_error())
        return data

    def _posted(self, obj):
        cache = getattr(self, "_posted_cache", None)
        if cache is None:
            self._posted_cache = {}
            cache = self._posted_cache
        key = obj.pk
        if key in cache:
            return cache[key]
        result = posted_site_for_assignment(obj)
        cache[key] = result
        return result

    def create(self, validated_data):
        site_id = validated_data.pop("site_id", None)
        validated_data.pop("date", None)
        assignment = super().create(validated_data)
        if site_id:
            request = self.context.get("request")
            fill_daily_sites(
                assignment,
                site_id,
                date=None,
                caller=getattr(request, "user", None),
            )
        return assignment

    def update(self, instance, validated_data):
        site_explicit = self.initial_data is not None and "site_id" in self.initial_data
        site_id = validated_data.pop("site_id", None)
        date = validated_data.pop("date", None)
        assignment = super().update(instance, validated_data)
        request = self.context.get("request")
        caller = getattr(request, "user", None)
        if site_id:
            fill_daily_sites(
                assignment,
                site_id,
                date=date,
                caller=caller,
            )
        elif site_explicit:
            clear_daily_sites(assignment, date=date)
        return assignment

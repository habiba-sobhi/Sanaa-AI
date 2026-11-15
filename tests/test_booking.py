"""Unit and Integration Tests for Certified Technician Booking Service (Part 8).

Verifies:
- Creation of valid technician booking requests with persistent storage
- Egyptian and international phone format validation
- Duplicate prevention within 30 minutes for identical phone and category
- Emergency hazard guard: life-threatening emergencies suppress commercial bookings
- Booking retrieval by ID and by session ID
- Route endpoints: POST /api/v1/booking/request and GET /api/v1/booking/{id}
"""

import os
import tempfile
import pytest
from fastapi import HTTPException

from app.api.routes import create_booking_request, get_booking_by_id, list_session_bookings
from app.api.schemas import BookingPathway, BookingRequest, MaintenanceCategory
from app.core.memory import InMemorySessionStorage
from app.services.booking_service import (
    BookingService,
    BookingValidationError,
    EmergencyHazardBookingError,
)


@pytest.fixture
def isolated_booking_service():
    """Provides a BookingService backed by an isolated temporary JSON file."""
    with tempfile.TemporaryDirectory() as temp_dir:
        storage_file = os.path.join(temp_dir, "test_bookings.json")
        yield BookingService(storage_path=storage_file)


class TestBookingServiceLogic:
    """Core logic tests for BookingService."""

    def test_create_valid_standard_booking(self, isolated_booking_service):
        """Verify successful creation of a standard scheduled booking."""
        req = BookingRequest(
            session_id="sess-book-1",
            customer_name="أحمد محمود",
            phone_number="01012345678",
            governorate="القاهرة",
            city_district="المعادي",
            address_line="شارع 9، عمارة 14، الدور الثالث",
            category=MaintenanceCategory.WASHING_MACHINE,
            urgency=BookingPathway.STANDARD,
            appliance_brand="Toshiba",
            appliance_model="Top Load 10Kg",
            problem_description="الغسالة مش بتعصر ومحتاجة تغيير طلمبة الطرد",
        )

        res = isolated_booking_service.create_booking(req)
        assert res.booking_id.startswith("BK-")
        assert res.status == "PENDING_CONFIRMATION"
        assert res.customer_name == "أحمد محمود"
        assert res.phone_number == "01012345678"
        assert "فني صيانة غسالات" in res.assigned_specialist_type
        assert "24 ساعة" in res.estimated_arrival_window
        assert res.is_live_backend_confirmed is False

    def test_create_emergency_maintenance_booking(self, isolated_booking_service):
        """Verify emergency maintenance booking sets accelerated response window."""
        req = BookingRequest(
            session_id="sess-book-2",
            customer_name="سارة خليل",
            phone_number="+201123456789",
            governorate="الجيزة",
            city_district="الدقي",
            address_line="ميدان المساحة، عمارة 5",
            category=MaintenanceCategory.REFRIGERATOR,
            urgency=BookingPathway.EMERGENCY_MAINTENANCE,
            appliance_brand="Sharp",
            appliance_model=None,
            problem_description="الثلاجة قاطعة تبريد تماماً وفيها أدوية مهمة محتاجة فني طارئ",
        )

        res = isolated_booking_service.create_booking(req)
        assert res.urgency == BookingPathway.EMERGENCY_MAINTENANCE
        assert "ساعتين إلى 4 ساعات" in res.estimated_arrival_window
        assert "تبريد وتكييف" in res.assigned_specialist_type

    def test_invalid_phone_number_rejected(self, isolated_booking_service):
        """Verify invalid phone numbers trigger BookingValidationError."""
        req = BookingRequest(
            session_id="sess-book-3",
            customer_name="عميل تجريبي",
            phone_number="invalid-1234",
            governorate="القاهرة",
            city_district="مدينة نصر",
            address_line="شارع عباس العقاد",
            category=MaintenanceCategory.ELECTRICAL,
            urgency=BookingPathway.STANDARD,
            problem_description="عطل في مفتاح الإنارة",
        )

        with pytest.raises(BookingValidationError) as exc_info:
            isolated_booking_service.create_booking(req)
        assert "رقم الهاتف غير صالح" in str(exc_info.value)

    def test_duplicate_prevention_returns_existing_booking(self, isolated_booking_service):
        """Submitting the same request twice within 30 minutes returns the existing booking."""
        req = BookingRequest(
            session_id="sess-book-4",
            customer_name="محمد طارق",
            phone_number="01234567890",
            governorate="الإسكندرية",
            city_district="سموحة",
            address_line="شارع فوزي معاذ",
            category=MaintenanceCategory.GAS_AND_PLUMBING,
            urgency=BookingPathway.STANDARD,
            problem_description="تسريب في محبس خلاط المطبخ",
        )

        res1 = isolated_booking_service.create_booking(req)
        res2 = isolated_booking_service.create_booking(req)

        assert res1.booking_id == res2.booking_id

    def test_active_emergency_hazard_suppresses_booking(self, isolated_booking_service):
        """Active life-threatening emergencies must strictly reject commercial bookings."""
        req = BookingRequest(
            session_id="sess-emergency-hazard",
            customer_name="خالد سعيد",
            phone_number="01512345678",
            governorate="القاهرة",
            city_district="حلوان",
            address_line="شارع راغب",
            category=MaintenanceCategory.GAS_AND_PLUMBING,
            urgency=BookingPathway.EMERGENCY_MAINTENANCE,
            problem_description="ريحة غاز قوية جداً والمحبس بيهرب في المطبخ",
        )

        with pytest.raises(EmergencyHazardBookingError) as exc_info:
            isolated_booking_service.create_booking(req, is_active_emergency=True)
        assert "خطر طارئ مباشر" in str(exc_info.value)
        assert "طوارئ الغاز 129" in str(exc_info.value)


class TestBookingEndpoints:
    """HTTP and route-level tests for booking endpoints."""

    def test_create_booking_endpoint(self, isolated_booking_service):
        """Verify POST /api/v1/booking/request endpoint directly."""
        storage = InMemorySessionStorage(max_turns=5)
        req = BookingRequest(
            session_id="endpoint-sess-1",
            customer_name="نورا عبد الله",
            phone_number="01099887766",
            governorate="القاهرة",
            city_district="التجمع الخامس",
            address_line="شارع التسعين الشمالي",
            category=MaintenanceCategory.WASHING_MACHINE,
            urgency=BookingPathway.STANDARD,
            problem_description="صوت تكتكة عالي أثناء برنامج الشطف",
        )

        res = create_booking_request(
            request=req,
            booking_service=isolated_booking_service,
            session_storage=storage,
        )
        assert res.booking_id.startswith("BK-")
        assert res.customer_name == "نورا عبد الله"

        # Verify retrieval by ID
        fetched = get_booking_by_id(
            booking_id=res.booking_id,
            booking_service=isolated_booking_service,
        )
        assert fetched.booking_id == res.booking_id
        assert fetched.phone_number == "01099887766"

        # Verify session listing
        session_list = list_session_bookings(
            session_id="endpoint-sess-1",
            booking_service=isolated_booking_service,
        )
        assert session_list.total_count == 1
        assert session_list.bookings[0].booking_id == res.booking_id

    def test_get_nonexistent_booking_raises_404(self, isolated_booking_service):
        """Verify non-existent booking ID raises HTTP 404."""
        with pytest.raises(HTTPException) as exc_info:
            get_booking_by_id(
                booking_id="BK-NONEXISTENT",
                booking_service=isolated_booking_service,
            )
        assert exc_info.value.status_code == 404

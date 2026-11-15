"""Technician Booking Service for Sana'a AI Platform.

Handles customer technician requests, validation, duplicate prevention,
safety hazard checks, and local persistent storage with an integration contract
for the future Sana'a backend dispatch engine.
"""

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

from app.api.schemas import (
    BookingPathway,
    BookingRequest,
    BookingResponse,
    MaintenanceCategory,
)
from app.core.escalation import SPECIALIST_MAP

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BOOKINGS_DIR = os.path.join(_BASE_DIR, "data", "bookings")
BOOKINGS_JSON = os.path.join(BOOKINGS_DIR, "bookings.json")


class BookingValidationError(Exception):
    """Raised when booking request data fails business validation."""
    pass


class EmergencyHazardBookingError(Exception):
    """Raised when an active life hazard prevents commercial technician dispatch."""
    pass


class BookingService:
    """Manages technician booking lifecycle and persistence."""

    def __init__(self, storage_path: Optional[str] = None):
        self.storage_path = storage_path or BOOKINGS_JSON
        self.storage_dir = os.path.dirname(self.storage_path)
        os.makedirs(self.storage_dir, exist_ok=True)
        self._bookings: Dict[str, Dict] = {}
        self._load_storage()

    def _load_storage(self) -> None:
        """Load existing bookings from disk."""
        if os.path.exists(self.storage_path):
            try:
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    self._bookings = json.load(f)
            except Exception as e:
                logger.error(f"Failed to load bookings from {self.storage_path}: {e}")
                self._bookings = {}
        else:
            self._bookings = {}

    def _save_storage(self) -> None:
        """Save in-memory bookings to disk atomically."""
        tmp_path = f"{self.storage_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self._bookings, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.storage_path)
        except Exception as e:
            logger.error(f"Failed to save bookings to {self.storage_path}: {e}")
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    @staticmethod
    def _validate_phone(phone: str) -> str:
        """Validate and clean phone number."""
        clean = re.sub(r"[\s\-\(\)]", "", phone.strip())
        # Egyptian format: 010, 011, 012, 015 or with +20
        eg_match = re.match(r"^(\+?20)?(0?1[0125]\d{8})$", clean)
        intl_match = re.match(r"^\+?[1-9]\d{8,14}$", clean)
        if not (eg_match or intl_match):
            raise BookingValidationError(
                "رقم الهاتف غير صالح. يرجى إدخال رقم هاتف صحيح (مثال: 01012345678 أو +201012345678)."
            )
        return clean

    def create_booking(
        self,
        request: BookingRequest,
        is_active_emergency: bool = False,
    ) -> BookingResponse:
        """Create and persist a technician booking request.

        Safety Rule: If an active life-threatening emergency is detected, commercial
        booking is rejected and redirected to official emergency services.
        """
        # 1. Safety Check: Life-threatening hazards reject commercial booking
        if is_active_emergency:
            raise EmergencyHazardBookingError(
                "لا يمكن حجز فني صيانة تجاري أثناء وجود خطر طارئ مباشر (تسريب غاز أو ماس كهربائي). "
                "يرجى إخلاء المكان فوراً والاتصال بطوارئ الغاز 129 أو طوارئ الكهرباء 121."
            )

        # 2. Validate Phone
        valid_phone = self._validate_phone(request.phone_number)

        # 3. Duplicate Prevention (same phone + category within 30 minutes)
        now = datetime.now(timezone.utc)
        thirty_mins_ago = now - timedelta(minutes=30)
        for existing in self._bookings.values():
            if (
                existing.get("phone_number") == valid_phone
                and existing.get("category") == request.category.value
            ):
                created_dt_str = existing.get("created_at")
                if created_dt_str:
                    try:
                        created_dt = datetime.fromisoformat(created_dt_str)
                        if created_dt > thirty_mins_ago:
                            # Return existing booking rather than creating a duplicate
                            return BookingResponse(**existing)
                    except Exception:
                        pass

        # 4. Generate Unique Booking ID
        booking_id = f"BK-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

        # 5. Determine Specialist and Response Window
        specialist_title = (
            SPECIALIST_MAP.get(request.category)
            or "فني صيانة منزلية متخصص ومعتمد"
        )

        if request.urgency == BookingPathway.EMERGENCY_MAINTENANCE:
            arrival_window = "خلال ساعتين إلى 4 ساعات (خدمة طوارئ مستعجلة)"
            safety_advisory = "يرجى فصل التيار الكهربائي أو غلق محبس المياه حتى وصول الفني."
            status_msg = "تم تسجيل طلب الصيانة الطارئة بنجاح! جاري توجيه أقرب فني معتمد متاح في نطاقك."
        else:
            arrival_window = "خلال 24 ساعة (زيارة مجدولة حسب الموعد المفضل)"
            safety_advisory = "تأكد من إيقاف تشغيل الجهاز وعدم محاولة فك الأجزاء الكهربائية قبل وصول الفني."
            status_msg = "تم استلام طلب حجز الفني بنجاح! سيتم التواصل معك هاتفياً لتأكيد الموعد النهائي."

        booking_data = {
            "booking_id": booking_id,
            "session_id": request.session_id,
            "status": "PENDING_CONFIRMATION",
            "customer_name": request.customer_name.strip(),
            "phone_number": valid_phone,
            "governorate": request.governorate.strip(),
            "city_district": request.city_district.strip(),
            "category": request.category.value,
            "urgency": request.urgency.value,
            "assigned_specialist_type": specialist_title,
            "estimated_arrival_window": arrival_window,
            "safety_advisory": safety_advisory,
            "message": status_msg,
            "created_at": now.isoformat(),
            "is_live_backend_confirmed": False,
            "preferred_date": request.preferred_date or None,
            "preferred_time_slot": request.preferred_time_slot or None,
        }

        # Save to memory and disk
        self._bookings[booking_id] = booking_data
        self._save_storage()

        return BookingResponse(**booking_data)

    def get_booking(self, booking_id: str) -> Optional[BookingResponse]:
        """Retrieve booking by ID."""
        data = self._bookings.get(booking_id)
        if data:
            return BookingResponse(**data)
        return None

    def list_bookings_for_session(self, session_id: str) -> List[BookingResponse]:
        """List all bookings associated with a chat session."""
        results = []
        for data in self._bookings.values():
            if data.get("session_id") == session_id:
                results.append(BookingResponse(**data))
        return results

    def list_all_bookings(self) -> List[BookingResponse]:
        """List all stored bookings."""
        return [BookingResponse(**data) for data in self._bookings.values()]


# Singleton instance
_booking_service: Optional[BookingService] = None


def get_booking_service() -> BookingService:
    """Dependency injection provider for BookingService."""
    global _booking_service
    if _booking_service is None:
        _booking_service = BookingService()
    return _booking_service

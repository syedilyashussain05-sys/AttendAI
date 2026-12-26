"""GPS geofence verification using Geopy ellipsoidal geodesic distance."""

from __future__ import annotations

from dataclasses import dataclass

from geopy.distance import geodesic

from app.config import get_settings


@dataclass(frozen=True)
class GeoVerificationResult:
    within_radius: bool
    distance_meters: float
    permitted_radius_meters: float
    accuracy_meters: float | None
    accuracy_acceptable: bool
    message: str


def verify_location(
    classroom_lat: float,
    classroom_lng: float,
    permitted_radius_meters: float,
    student_lat: float,
    student_lng: float,
    accuracy_meters: float | None = None,
) -> GeoVerificationResult:
    """Compute exact geodesic distance between classroom and student coordinates."""
    settings = get_settings()

    if not (-90.0 <= classroom_lat <= 90.0 and -180.0 <= classroom_lng <= 180.0):
        raise ValueError("Invalid classroom GPS coordinates.")
    if not (-90.0 <= student_lat <= 90.0 and -180.0 <= student_lng <= 180.0):
        raise ValueError("Invalid student GPS coordinates.")

    distance_m = float(
        geodesic((classroom_lat, classroom_lng), (student_lat, student_lng)).meters
    )
    distance_rounded = round(distance_m, 2)

    # Guard against overly coarse IP-based geolocation masquerading as GPS
    accuracy_ok = True
    if accuracy_meters is not None and accuracy_meters > settings.max_gps_accuracy_meters:
        accuracy_ok = False

    within = distance_m <= permitted_radius_meters and accuracy_ok

    if not accuracy_ok:
        msg = (
            f"GPS signal accuracy is too low (±{accuracy_meters:.0f}m > "
            f"max ±{settings.max_gps_accuracy_meters:.0f}m). Enable high-accuracy GPS outdoors/near window."
        )
    elif distance_m <= permitted_radius_meters:
        msg = f"Location verified: {distance_rounded:.1f}m from classroom (limit {permitted_radius_meters:.0f}m)."
    else:
        msg = (
            f"Outside classroom geofence: {distance_rounded:.1f}m away "
            f"(permitted radius {permitted_radius_meters:.0f}m)."
        )

    return GeoVerificationResult(
        within_radius=within,
        distance_meters=distance_rounded,
        permitted_radius_meters=permitted_radius_meters,
        accuracy_meters=round(accuracy_meters, 1) if accuracy_meters is not None else None,
        accuracy_acceptable=accuracy_ok,
        message=msg,
    )

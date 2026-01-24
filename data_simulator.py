"""
Wearable Device Telemetry Data Simulator
Generates realistic sensor data for IoT wearable devices with Wi-R communication metrics
"""

import random
import numpy as np
from datetime import datetime, timedelta
import json
import uuid
from typing import List, Dict
from enum import Enum


class DeviceStatus(Enum):
    ACTIVE = "active"
    IDLE = "idle"
    SLEEPING = "sleeping"
    CHARGING = "charging"
    OFFLINE = "offline"


class WearableDataSimulator:
    """Simulates a single wearable device generating telemetry data"""
    
    def __init__(self, device_id: str, device_type: str = "fitness_tracker"):
        self.device_id = device_id
        self.device_type = device_type
        self.firmware_version = f"v{random.randint(1, 3)}.{random.randint(0, 9)}.{random.randint(0, 20)}"
        
        # Baseline physiological metrics (varies per "user")
        self.base_heart_rate = random.randint(60, 80)
        self.base_temp = random.uniform(36.5, 37.2)
        self.user_age = random.randint(20, 65)
        
        # Device state
        self.battery_level = random.uniform(70, 100)
        self.total_data_transmitted_mb = 0
        self.device_start_time = datetime.now() - timedelta(days=random.randint(1, 90))
        
    def _get_device_status(self, hour: int) -> DeviceStatus:
        """Determine device status based on time of day"""
        if 23 <= hour or hour < 6:
            return DeviceStatus.SLEEPING
        elif 6 <= hour < 7:
            return DeviceStatus.ACTIVE  # Morning activity
        elif random.random() < 0.05:
            return DeviceStatus.CHARGING
        elif random.random() < 0.02:
            return DeviceStatus.OFFLINE
        elif random.random() < 0.3:
            return DeviceStatus.ACTIVE
        else:
            return DeviceStatus.IDLE
    
    def _generate_heart_rate(self, hour: int, status: DeviceStatus) -> float:
        """Generate realistic heart rate based on time and activity"""
        if status == DeviceStatus.SLEEPING:
            hr = self.base_heart_rate - random.randint(10, 20)
        elif status == DeviceStatus.ACTIVE:
            # Simulate exercise
            hr = self.base_heart_rate + random.randint(20, 60)
        elif status == DeviceStatus.CHARGING or status == DeviceStatus.OFFLINE:
            return None
        else:  # IDLE
            hr = self.base_heart_rate + random.randint(-5, 10)
        
        # Add realistic noise
        hr += np.random.normal(0, 2)
        return round(max(40, min(200, hr)), 1)
    
    def _generate_steps(self, hour: int, status: DeviceStatus) -> int:
        """Generate step count based on activity level"""
        if status == DeviceStatus.ACTIVE:
            return random.randint(50, 200)  # Steps in last 5 min
        elif status == DeviceStatus.IDLE:
            return random.randint(0, 20)
        else:
            return 0
    
    def _generate_wir_metrics(self, status: DeviceStatus) -> Dict:
        """Generate Wi-R specific communication metrics"""
        if status == DeviceStatus.OFFLINE:
            return {
                "data_transfer_rate_mbps": 0,
                "energy_per_bit_nj": 0,
                "signal_strength_dbm": None,
                "connection_quality": 0
            }
        
        # Wi-R is 100x more efficient than Bluetooth
        # Bluetooth: ~10 nJ/bit, Wi-R: ~0.08 nJ/bit
        base_efficiency = 0.08
        
        if status == DeviceStatus.ACTIVE:
            # Higher data transfer during activity
            transfer_rate = random.uniform(5, 10)
            efficiency_variance = random.uniform(0.92, 1.05)  # Slightly less efficient at high speeds
        else:
            transfer_rate = random.uniform(0.5, 3)
            efficiency_variance = random.uniform(0.95, 1.02)
        
        return {
            "data_transfer_rate_mbps": round(transfer_rate, 2),
            "energy_per_bit_nj": round(base_efficiency * efficiency_variance, 4),
            "signal_strength_dbm": random.randint(-50, -20),  # Stronger signal (near-field)
            "connection_quality": round(random.uniform(85, 99.9), 2)  # Very stable
        }
    
    def _update_battery(self, status: DeviceStatus, wir_metrics: Dict):
        """Update battery level based on usage"""
        if status == DeviceStatus.CHARGING:
            self.battery_level = min(100, self.battery_level + random.uniform(5, 10))
        else:
            # Wi-R's extreme efficiency means very slow battery drain
            drain_rate = 0.01  # Base drain per reading
            
            if status == DeviceStatus.ACTIVE:
                drain_rate *= 2
            
            # Additional drain based on data transfer
            data_drain = wir_metrics["data_transfer_rate_mbps"] * 0.001
            
            self.battery_level = max(0, self.battery_level - (drain_rate + data_drain))
        
        return round(self.battery_level, 2)
    
    def generate_data_point(self, timestamp: datetime) -> Dict:
        """Generate a single telemetry data point"""
        hour = timestamp.hour
        status = self._get_device_status(hour)
        
        # Generate all metrics
        heart_rate = self._generate_heart_rate(hour, status)
        steps = self._generate_steps(hour, status)
        wir_metrics = self._generate_wir_metrics(status)
        
        # Update device state
        if wir_metrics["data_transfer_rate_mbps"] > 0:
            self.total_data_transmitted_mb += (wir_metrics["data_transfer_rate_mbps"] * 5 / 60)  # 5 sec intervals
        
        battery = self._update_battery(status, wir_metrics)
        
        # Body temperature (slightly elevated during activity)
        if status == DeviceStatus.ACTIVE:
            temp = self.base_temp + random.uniform(0.2, 0.8)
        else:
            temp = self.base_temp + random.uniform(-0.2, 0.3)
        
        data_point = {
            # Device identification
            "device_id": self.device_id,
            "device_type": self.device_type,
            "firmware_version": self.firmware_version,
            "timestamp": timestamp.isoformat(),
            
            # Device status
            "status": status.value,
            "battery_percentage": battery,
            "uptime_hours": round((timestamp - self.device_start_time).total_seconds() / 3600, 2),
            
            # Physiological metrics
            "heart_rate_bpm": heart_rate,
            "body_temperature_c": round(temp, 2) if status != DeviceStatus.OFFLINE else None,
            "steps_count": steps,
            "calories_burned": round(steps * 0.04, 2) if steps > 0 else 0,
            
            # Wi-R Communication metrics
            "wir_data_rate_mbps": wir_metrics["data_transfer_rate_mbps"],
            "wir_energy_efficiency_nj_per_bit": wir_metrics["energy_per_bit_nj"],
            "wir_signal_strength_dbm": wir_metrics["signal_strength_dbm"],
            "wir_connection_quality_percent": wir_metrics["connection_quality"],
            "total_data_transmitted_mb": round(self.total_data_transmitted_mb, 2),
            
            # Data quality
            "data_quality_score": round(random.uniform(95, 100), 2) if status != DeviceStatus.OFFLINE else 0,
            "anomaly_detected": random.random() < 0.01  # 1% chance of anomaly
        }
        
        return data_point


class DeviceFleet:
    """Manages multiple wearable devices"""
    
    def __init__(self, num_devices: int = 20):
        self.devices = []
        device_types = ["fitness_tracker", "smartwatch", "health_monitor", "sports_band"]
        
        for i in range(num_devices):
            device_id = f"WIR-{uuid.uuid4().hex[:8].upper()}"
            device_type = random.choice(device_types)
            self.devices.append(WearableDataSimulator(device_id, device_type))
        
        print(f"✓ Initialized fleet with {num_devices} devices")
    
    def generate_batch(self, timestamp: datetime) -> List[Dict]:
        """Generate data from all devices at given timestamp"""
        batch = []
        for device in self.devices:
            data_point = device.generate_data_point(timestamp)
            batch.append(data_point)
        return batch
    
    def generate_historical_data(self, days: int = 30, interval_minutes: int = 5) -> List[Dict]:
        """Generate historical data for specified number of days"""
        print(f"\nGenerating {days} days of historical data...")
        all_data = []
        
        start_date = datetime.now() - timedelta(days=days)
        current_time = start_date
        end_time = datetime.now()
        
        data_points = 0
        while current_time < end_time:
            batch = self.generate_batch(current_time)
            all_data.extend(batch)
            data_points += len(batch)
            current_time += timedelta(minutes=interval_minutes)
            
            # Progress indicator
            if data_points % 5000 == 0:
                print(f"  Generated {data_points:,} data points...")
        
        print(f"✓ Generated {len(all_data):,} total data points")
        return all_data
    
    def save_to_json(self, data: List[Dict], filename: str):
        """Save data to JSON file"""
        with open(filename, 'w') as f:
            json.dump(data, f, indent=2)
        print(f"✓ Saved data to {filename}")
    
    def save_to_csv(self, data: List[Dict], filename: str):
        """Save data to CSV file"""
        import csv
        
        if not data:
            return
        
        keys = data[0].keys()
        with open(filename, 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(data)
        print(f"✓ Saved data to {filename}")


# Example usage
if __name__ == "__main__":
    print("=" * 60)
    print("Wearable Device Telemetry Data Simulator")
    print("Wi-R Technology - Energy Efficient IoT Communication")
    print("=" * 60)
    
    # Create device fleet
    fleet = DeviceFleet(num_devices=20)
    
    # Generate 7 days of historical data (5-minute intervals)
    historical_data = fleet.generate_historical_data(days=7, interval_minutes=5)
    
    # Save in both formats
    fleet.save_to_json(historical_data, "wearable_telemetry_data.json")
    fleet.save_to_csv(historical_data, "wearable_telemetry_data.csv")
    
    print("\n" + "=" * 60)
    print("Sample Data Point:")
    print("=" * 60)
    print(json.dumps(historical_data[0], indent=2))
    
    print("\n✓ Data generation complete!")
    print(f"  Total devices: {len(fleet.devices)}")
    print(f"  Total data points: {len(historical_data):,}")
    print(f"  Time range: 7 days")
    print(f"  Data interval: 5 minutes")
#!/usr/bin/env python3

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import requests


class FlickrDownloader:
    def __init__(self):
        self.api_key = None
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })

    def extract_api_key(self, url):
        """Extract API key from Flickr page HTML"""
        try:
            response = self.session.get(url)
            response.raise_for_status()
            
            # Search for root.YUI_config.flickr.api.site_key = "..."
            match = re.search(r'root\.YUI_config\.flickr\.api\.site_key\s*=\s*["\']([^"\']+)["\']', response.text)
            if match:
                return match.group(1)
            
            # Fallback: search for api.site_key
            match = re.search(r'site_key["\']?\s*:\s*["\']([^"\']+)["\']', response.text)
            if match:
                return match.group(1)
            
            print("Warning: Could not extract API key from page")
            return None
        except Exception as e:
            print(f"Error extracting API key: {e}")
            return None

    def parse_url(self, url):
        """Parse Flickr URL and determine type"""
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split('/') if p]
        
        # User photo: /photos/USER_ID/PHOTO_ID/
        if len(path_parts) >= 3 and path_parts[0] == 'photos':
            user_id = path_parts[1]
            photo_id = path_parts[2]
            return {
                'type': 'user_photo',
                'user_id': user_id,
                'photo_id': photo_id
            }
        
        # User photostream: /photos/USER_ID/
        if len(path_parts) == 2 and path_parts[0] == 'photos':
            return {
                'type': 'user_stream',
                'user_id': path_parts[1]
            }
        
        # Group pool: /groups/GROUP_ID/pool/
        if len(path_parts) >= 3 and path_parts[0] == 'groups' and path_parts[2] == 'pool':
            return {
                'type': 'group_pool',
                'group_id': path_parts[1]
            }
        
        # Group photo: /photos/USERNAME/PHOTO_ID/in/pool-GROUP_ID/
        query = parse_qs(parsed.query)
        if 'in' in query or '/in/pool-' in url:
            match = re.search(r'/in/pool-([^/]+)', url)
            if match:
                photo_id = path_parts[2] if len(path_parts) >= 3 else None
                return {
                    'type': 'group_photo',
                    'group_id': match.group(1),
                    'photo_id': photo_id
                }
        
        return None

    def get_highest_resolution(self, photo_data):
        """Extract highest resolution image URL from photo data"""
        sizes = []
        
        # All possible size suffixes
        suffixes = ['o', '6k', '5k', '4k', 'f', '3k', 'k', 'h', 'l', 'c', 'z', 'm', 'w', 'n', 's', 't', 'q', 'sq']
        
        for suffix in suffixes:
            url_key = f'url_{suffix}'
            width_key = f'width_{suffix}'
            height_key = f'height_{suffix}'
            
            if url_key in photo_data and width_key in photo_data and height_key in photo_data:
                width = int(photo_data[width_key])
                height = int(photo_data[height_key])
                sizes.append({
                    'url': photo_data[url_key],
                    'width': width,
                    'height': height,
                    'area': width * height
                })
        
        if not sizes:
            return None
        
        # Sort by area (largest first)
        sizes.sort(key=lambda x: x['area'], reverse=True)
        return sizes[0]

    def fetch_user_photos(self, user_id, page=1):
        """Fetch user photos from API"""
        if not self.api_key:
            return None
        
        url = 'https://api.flickr.com/services/rest'
        params = {
            'method': 'flickr.people.getPhotos',
            'api_key': self.api_key,
            'user_id': user_id,
            'per_page': 500,
            'page': page,
            'extras': 'secret_k,secret_h,url_sq,url_q,url_t,url_s,url_n,url_w,url_m,url_z,url_c,url_l,url_h,url_k,url_3k,url_4k,url_f,url_5k,url_6k,url_o',
            'format': 'json',
            'nojsoncallback': 1
        }
        
        try:
            response = self.session.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            print(f"Error fetching user photos: {e}")
            return None

    def fetch_group_photos(self, group_id, page=1):
        """Fetch group pool photos from API"""
        if not self.api_key:
            return None
        
        url = 'https://api.flickr.com/services/rest'
        params = {
            'method': 'flickr.groups.pools.getPhotos',
            'api_key': self.api_key,
            'group_id': group_id,
            'per_page': 500,
            'page': page,
            'extras': 'secret_k,secret_h,url_sq,url_q,url_t,url_s,url_n,url_w,url_m,url_z,url_c,url_l,url_h,url_k,url_3k,url_4k,url_f,url_5k,url_6k,url_o',
            'format': 'json',
            'nojsoncallback': 1,
            'get_group_info': 1
        }
        
        try:
            response = self.session.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            print(f"Error fetching group photos: {e}")
            return None

    def sanitize_filename(self, filename):
        """Sanitize filename for filesystem"""
        # Remove invalid characters
        filename = re.sub(r'[<>:"/\\|?*]', '', filename)
        filename = filename.strip()
        if not filename:
            filename = 'untitled'
        return filename

    def get_unique_filename(self, directory, base_name, extension):
        """Get unique filename by appending (1), (2), etc."""
        filename = f"{base_name}{extension}"
        filepath = os.path.join(directory, filename)
        
        if not os.path.exists(filepath):
            return filepath
        
        counter = 1
        while True:
            filename = f"{base_name} ({counter}){extension}"
            filepath = os.path.join(directory, filename)
            if not os.path.exists(filepath):
                return filepath
            counter += 1

    def download_image(self, url, filepath):
        """Download image from URL to filepath"""
        try:
            response = self.session.get(url, stream=True)
            response.raise_for_status()
            
            with open(filepath, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            return True
        except Exception as e:
            print(f"Warning: Failed to download {url}: {e}")
            return False

    def gather_all_photos(self, fetch_func, identifier):
        """Gather all photos across all pages"""
        all_photos = []
        page = 1
        
        while True:
            print(f"Gathering page {page}")
            data = fetch_func(identifier, page)
            
            if not data or 'photos' not in data:
                break
            
            photos = data['photos']
            all_photos.extend(photos.get('photo', []))
            
            if page >= photos.get('pages', 1):
                break
            
            page += 1
        
        return all_photos

    def find_photo_in_pages(self, fetch_func, identifier, photo_id):
        """Find specific photo by paginating through results"""
        page = 1
        
        while True:
            print(f"Searching page {page}")
            data = fetch_func(identifier, page)
            
            if not data or 'photos' not in data:
                return None
            
            photos = data['photos']
            for photo in photos.get('photo', []):
                if photo['id'] == photo_id:
                    return photo
            
            if page >= photos.get('pages', 1):
                break
            
            page += 1
        
        return None

    def process_photos(self, photos, output_dir, output_json=False, json_filename=None):
        """Process and download/save photos"""
        results = []
        
        for idx, photo in enumerate(photos, 1):
            photo_id = photo.get('id', 'unknown')
            title = photo.get('title', 'untitled')
            
            # Get highest resolution
            best = self.get_highest_resolution(photo)
            
            if not best or not best['url']:
                print(f"Warning: No URL found for photo {photo_id} ({title})")
                results.append({
                    'id': photo_id,
                    'name': title,
                    'width': 0,
                    'height': 0,
                    'url': ''
                })
                continue
            
            if output_json:
                results.append({
                    'id': photo_id,
                    'name': title,
                    'width': best['width'],
                    'height': best['height'],
                    'url': best['url']
                })
            else:
                # Download image
                print(f"Downloading {idx}/{len(photos)} ({title})")
                
                # Determine file extension from URL
                ext = os.path.splitext(urlparse(best['url']).path)[1] or '.jpg'
                safe_title = self.sanitize_filename(title)
                
                filepath = self.get_unique_filename(output_dir, safe_title, ext)
                
                if not self.download_image(best['url'], filepath):
                    continue
        
        if output_json and json_filename:
            with open(json_filename, 'w', encoding='utf-8') as f:
                json.dump(results, f, indent=2, ensure_ascii=False)
            print(f"Saved metadata to {json_filename}")

    def run(self, url, output_json=False):
        """Main execution function"""
        # Parse URL
        info = self.parse_url(url)
        if not info:
            print("Error: Could not parse Flickr URL")
            return 1
        
        # Extract API key
        self.api_key = self.extract_api_key(url)
        if not self.api_key:
            print("Error: Could not extract API key")
            return 1
        
        print(f"API Key: {self.api_key}")
        
        # Handle different URL types
        if info['type'] == 'user_photo':
            # Single user photo
            print(f"Fetching user photo {info['photo_id']}...")
            photo = self.find_photo_in_pages(self.fetch_user_photos, info['user_id'], info['photo_id'])
            
            if not photo:
                print("Error: Photo not found")
                return 1
            
            output_dir = '.'
            json_filename = f"{info['user_id']}.json" if output_json else None
            self.process_photos([photo], output_dir, output_json, json_filename)
        
        elif info['type'] == 'user_stream':
            # User photostream
            print(f"Fetching user photostream {info['user_id']}...")
            photos = self.gather_all_photos(self.fetch_user_photos, info['user_id'])
            
            if not photos:
                print("Error: No photos found")
                return 1
            
            print(f"Found {len(photos)} photos")
            
            if output_json:
                json_filename = f"{info['user_id']}.json"
                self.process_photos(photos, '.', True, json_filename)
            else:
                output_dir = info['user_id']
                os.makedirs(output_dir, exist_ok=True)
                self.process_photos(photos, output_dir, False)
        
        elif info['type'] == 'group_photo':
            # Single group photo
            print(f"Fetching group photo {info['photo_id']}...")
            photo = self.find_photo_in_pages(self.fetch_group_photos, info['group_id'], info['photo_id'])
            
            if not photo:
                print("Error: Photo not found")
                return 1
            
            output_dir = '.'
            json_filename = f"{info['group_id']}.json" if output_json else None
            self.process_photos([photo], output_dir, output_json, json_filename)
        
        elif info['type'] == 'group_pool':
            # Group pool
            print(f"Fetching group pool {info['group_id']}...")
            photos = self.gather_all_photos(self.fetch_group_photos, info['group_id'])
            
            if not photos:
                print("Error: No photos found")
                return 1
            
            print(f"Found {len(photos)} photos")
            
            if output_json:
                json_filename = f"{info['group_id']}.json"
                self.process_photos(photos, '.', True, json_filename)
            else:
                output_dir = info['group_id']
                os.makedirs(output_dir, exist_ok=True)
                self.process_photos(photos, output_dir, False)
        
        print("Done!")
        return 0


def main():
    parser = argparse.ArgumentParser(
        description='Download publicly available Flickr images in highest resolution'
    )
    parser.add_argument('url', help='Flickr URL (photo, photostream, or group)')
    parser.add_argument('--output-json', action='store_true',
                       help='Output metadata JSON instead of downloading images')
    
    args = parser.parse_args()
    
    downloader = FlickrDownloader()
    return downloader.run(args.url, args.output_json)


if __name__ == '__main__':
    sys.exit(main())
